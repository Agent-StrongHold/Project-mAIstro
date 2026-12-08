"""Adoption flow failures (#2725).

Every failure the trial-offer flow raises is named so callers can map them to
honest HTTP/UX outcomes instead of guessing from bare exceptions. None of them
carry originating interaction data: messages quote ids and policy facts only.
"""

from __future__ import annotations


class AdoptionError(Exception):
    """Base class for the post-settlement adoption flow."""


class UnsettledInteractionError(AdoptionError):
    """The settlement evidence does not describe a confirmed settlement.

    Receipts, offers and decisions exist only downstream of confirmed
    settlement; offering anything before settlement would gate or sell during
    an unresolved interaction, which the epic forbids.
    """


class TrialProhibitedError(AdoptionError):
    """Promotion is prohibited for this interaction (tenant policy ``off``).

    Raised when a trial would be accepted on a surface whose resolved
    promotion mode is ``off``. Declining stays available.
    """


class ExplicitConsentRequiredError(AdoptionError):
    """A trial cannot be accepted without acknowledged explicit consent.

    There is no implied or assumed consent path: acceptance requires the
    acknowledged flag and the consent text version actually shown.
    """


class VerifiedIdentityRequiredError(AdoptionError):
    """Registration reuse needs the previously verified identity reference.

    Acceptance streamlines registration by reusing an identity the external
    gateway already verified (#2714 seam). An acceptance without that
    reference cannot be provisioned and is rejected rather than silently
    downgraded to an anonymous signup.
    """


class ProvisionerRequiredError(AdoptionError):
    """Acceptance without a wired account provisioner fails closed.

    No hidden account creation: if no explicit-registration provisioner
    (#2714 seam) is wired, the flow must fail the acceptance instead of
    pretending a trial started.
    """


class DecisionConflictError(AdoptionError):
    """One settlement may record exactly one trial decision.

    A second, different decision for the same settlement is refused; the
    recorded one stands and the settled interaction is untouched.
    """


class DecisionIntegrityError(AdoptionError):
    """A recorded decision no longer matches the deterministic derivation.

    Raised when a replayed decision names a different offer identity than the
    derivation now yields: the flow refuses to silently re-bind consent to a
    changed offer.
    """
