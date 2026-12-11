"""Certification is contract-based: replay, pinned SHA, adversarial proof.

Fleet scars #1 and #3 (#2625): premature merges — WIP/claim-stake PRs
auto-merged without verification — and certification by AC count, which the
adversarial audit rejected. The fix class is that certification requires a
named contract replayed at a pinned develop SHA, a finish_reason-complete
artifact, a named adversarial verifier, and machine dependency evidence.
Claim-stake artifacts cannot be certified at all, an acceptance-criteria count
is not a contract, and prose markers are never evidence.
"""

from __future__ import annotations

from dataclasses import dataclass

from maistro.factory.completion import COMPLETE_FINISH_REASON
from maistro.factory.dependency_gates import DependencyClaim, prose_only_claim
from maistro.factory.verdicts import Verdict


@dataclass(frozen=True, slots=True)
class ContractReplay:
    """One replay of a named contract at a pinned develop SHA."""

    contract_id: str
    develop_sha: str
    passed: bool


@dataclass(frozen=True, slots=True)
class AdversarialVerify:
    """One adversarial verification, attributed to a named verifier.

    ``verifier`` is the accountable actor. Certification refuses an anonymous
    verification for the same reason an audit rejects unattributed claims.
    """

    passed: bool
    verifier: str


@dataclass(frozen=True, slots=True)
class CertificationClaim:
    """Everything a work item asserts toward certification — and no more.

    ``is_claim_stake`` marks WIP/claim-stake artifacts, which cannot enter
    certification at all. ``ac_count_claimed`` marks claims that assert
    completion by counting acceptance criteria; with no named contract that is
    the rejected AC-count close, not certification. ``dependency`` carries the
    claim's dependency evidence; ``None`` means the work claims no dependency.
    """

    replay: ContractReplay
    verify: AdversarialVerify
    finish_reason: str
    is_claim_stake: bool
    ac_count_claimed: bool
    dependency: DependencyClaim | None = None


def _replay_refusal(replay: ContractReplay) -> Verdict | None:
    """The first replay defect, in scar order: identity, pin, pass."""
    if not replay.contract_id:
        return Verdict(ok=False, reason="certification requires a named contract")
    if not replay.develop_sha:
        return Verdict(
            ok=False,
            reason="contract replay must be pinned to a develop SHA",
        )
    if not replay.passed:
        return Verdict(
            ok=False,
            reason=f"contract {replay.contract_id!r} replay failed",
        )
    return None


def _verify_refusal(verify: AdversarialVerify) -> Verdict | None:
    """The first verification defect: pass, then an accountable verifier."""
    if not verify.passed:
        return Verdict(ok=False, reason="adversarial verification did not pass")
    if not verify.verifier:
        return Verdict(ok=False, reason="adversarial verification must name its verifier")
    return None


def certify(claim: CertificationClaim) -> Verdict:
    """Certify a work item only on contract + SHA + proof.

    Order mirrors the scars: claim-stake refusal first (a WIP artifact is
    uncertifiable regardless of its evidence), then prose-evidence refusal,
    then the contract replay (identity, pinned SHA, pass), then the
    adversarial verification, then artifact completeness.
    """
    if claim.is_claim_stake:
        return Verdict(
            ok=False,
            reason="claim-stake artifacts cannot be certified; land the real change",
        )
    if claim.dependency is not None and prose_only_claim(claim.dependency):
        return Verdict(
            ok=False,
            reason=(
                "dependency evidence is marker prose; gates verify real machine state, never prose"
            ),
        )
    if claim.ac_count_claimed and not claim.replay.contract_id:
        return Verdict(
            ok=False,
            reason=(
                "an acceptance-criteria count is not a machine contract; "
                "certification replays a named contract"
            ),
        )
    refusal = _replay_refusal(claim.replay) or _verify_refusal(claim.verify)
    if refusal is not None:
        return refusal
    if claim.finish_reason != COMPLETE_FINISH_REASON:
        return Verdict(
            ok=False,
            reason=(
                f"artifact finish_reason is {claim.finish_reason!r}; only a "
                f"{COMPLETE_FINISH_REASON!r} artifact certifies"
            ),
        )
    return Verdict(
        ok=True,
        reason=(
            f"contract {claim.replay.contract_id!r} replayed at "
            f"{claim.replay.develop_sha} with adversarial proof"
        ),
    )


__all__ = [
    "AdversarialVerify",
    "CertificationClaim",
    "ContractReplay",
    "certify",
]
