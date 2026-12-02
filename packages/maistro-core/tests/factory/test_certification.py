"""Scar-1/3 contract tests: certification needs contract + SHA + proof.

#2625 scars 1 and 3: premature merges of WIP/claim-stake PRs, and
certification by acceptance-criteria count, rejected by adversarial audit.
Every test here fails if a claim-stake artifact certifies, an AC count
substitutes for a named contract, or an unpinned/anonymized/unclean claim
passes.
"""

from __future__ import annotations

import pytest

from maistro.factory.certification import (
    AdversarialVerify,
    CertificationClaim,
    ContractReplay,
    certify,
)
from maistro.factory.dependency_gates import DependencyClaim

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.scope("unit"),
]


def _claim(
    *,
    contract_id: str = "CONTRACT-1",
    develop_sha: str = "a" * 40,
    replay_passed: bool = True,
    verify_passed: bool = True,
    verifier: str = "adversarial-agent-7",
    finish_reason: str = "stop",
    is_claim_stake: bool = False,
    ac_count_claimed: bool = False,
    dependency: DependencyClaim | None = None,
) -> CertificationClaim:
    return CertificationClaim(
        replay=ContractReplay(
            contract_id=contract_id,
            develop_sha=develop_sha,
            passed=replay_passed,
        ),
        verify=AdversarialVerify(passed=verify_passed, verifier=verifier),
        finish_reason=finish_reason,
        is_claim_stake=is_claim_stake,
        ac_count_claimed=ac_count_claimed,
        dependency=dependency,
    )


def test_fully_evidenced_claim_certifies() -> None:
    verdict = certify(_claim())

    assert verdict.ok is True
    assert "replayed at" in verdict.reason
    assert "adversarial proof" in verdict.reason


def test_claim_stake_cannot_certify() -> None:
    """A WIP/claim-stake artifact is refused even with perfect evidence."""
    verdict = certify(_claim(is_claim_stake=True))

    assert verdict.ok is False
    assert "claim-stake" in verdict.reason


def test_claim_stake_refusal_precedes_every_other_check() -> None:
    """The refusal order mirrors the scars: WIP fails before evidence is read."""
    worst = _claim(
        is_claim_stake=True,
        contract_id="",
        develop_sha="",
        replay_passed=False,
        verify_passed=False,
        verifier="",
        finish_reason="length",
    )

    verdict = certify(worst)

    assert verdict.ok is False
    assert "claim-stake" in verdict.reason


def test_ac_count_without_a_contract_is_not_certification() -> None:
    """The AC-count close (#1199 precedent) is refused without a named contract."""
    verdict = certify(_claim(ac_count_claimed=True, contract_id=""))

    assert verdict.ok is False
    assert "not a machine contract" in verdict.reason


def test_ac_count_with_a_contract_replays_normally() -> None:
    """An AC count alongside a real replay is harmless bookkeeping."""
    verdict = certify(_claim(ac_count_claimed=True))

    assert verdict.ok is True


def test_unnamed_contract_is_refused() -> None:
    verdict = certify(_claim(contract_id=""))

    assert verdict.ok is False
    assert "named contract" in verdict.reason


def test_unpinned_replay_is_refused() -> None:
    """Certification requires the contract replay pinned to a develop SHA."""
    verdict = certify(_claim(develop_sha=""))

    assert verdict.ok is False
    assert "pinned to a develop SHA" in verdict.reason


def test_failed_replay_is_refused_and_names_the_contract() -> None:
    verdict = certify(_claim(replay_passed=False))

    assert verdict.ok is False
    assert "CONTRACT-1" in verdict.reason


def test_failed_adversarial_verification_is_refused() -> None:
    verdict = certify(_claim(verify_passed=False))

    assert verdict.ok is False
    assert "adversarial verification" in verdict.reason


def test_anonymous_verifier_is_refused() -> None:
    verdict = certify(_claim(verifier=""))

    assert verdict.ok is False
    assert "name its verifier" in verdict.reason


def test_truncated_artifact_cannot_certify() -> None:
    """Scar 4 holds inside certification too: a capped artifact is not done."""
    verdict = certify(_claim(finish_reason="length"))

    assert verdict.ok is False
    assert "length" in verdict.reason


def test_prose_only_dependency_evidence_is_refused() -> None:
    """A dependency story carried in marker prose is not machine evidence."""
    prose = DependencyClaim(
        work_id="worker-2",
        depends_on_work_id="worker-1",
        marker_text="DEPENDENCY_BLOCKED",
    )

    verdict = certify(_claim(dependency=prose))

    assert verdict.ok is False
    assert "marker prose" in verdict.reason


def test_claiming_no_dependency_certifies_without_one() -> None:
    """Leaf work has no dependency claim; certification proceeds."""
    verdict = certify(_claim(dependency=None))

    assert verdict.ok is True
