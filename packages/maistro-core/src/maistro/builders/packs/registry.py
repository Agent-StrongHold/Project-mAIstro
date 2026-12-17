"""Governed model-pack activation (SPEC-121526-2cb5 / ADR-100126-a9c4)."""

from __future__ import annotations

from dataclasses import dataclass, field

from maistro.builders.packs.compile import AdapterProfile
from maistro.governance.promotion import (
    CandidateChange,
    EvaluationEvidence,
    PromotionApproval,
    PromotionContract,
    PromotionLedger,
    PromotionRefused,
    PromotionScope,
)


class PackActivationError(Exception):
    """Pack registry refused activation."""


@dataclass
class ModelPackRegistry:
    """In-memory active packs — production stores follow the same gate."""

    _active: dict[str, AdapterProfile] = field(default_factory=dict)
    _contract: PromotionContract = field(
        default_factory=lambda: PromotionContract(
            protected_refs={scope: frozenset() for scope in PromotionScope},
            ledger=PromotionLedger(),
        )
    )

    def activate_pack_candidate(
        self,
        candidate: CandidateChange,
        approval: PromotionApproval | None,
        profile: AdapterProfile,
    ) -> AdapterProfile:
        if approval is None:
            raise PackActivationError("governance error: promotion approval required")
        if candidate.scope is not PromotionScope.ROUTING_CONFIG:
            raise PackActivationError(
                "governance error: pack candidates must use routing_config scope"
            )
        try:
            self._contract.promote(
                candidate,
                approval,
                current_version=0,
                current_content_hash=candidate.base_content_hash,
            )
        except PromotionRefused as exc:
            raise PackActivationError(f"governance error: {exc}") from exc
        self._active[profile.pack_id] = profile
        return profile

    def get(self, pack_id: str) -> AdapterProfile | None:
        return self._active.get(pack_id)

    def list_active(self) -> tuple[AdapterProfile, ...]:
        """Return active compiled packs sorted by pack_id (read-only snapshot)."""
        return tuple(self._active[key] for key in sorted(self._active))

    @property
    def promotion_ledger(self) -> PromotionLedger:
        """Read-only access to the underlying governance PromotionLedger."""
        return self._contract.ledger


def activate_pack_candidate(
    registry: ModelPackRegistry,
    *,
    pack_id: str,
    base_hash: str,
    proposed_hash: str,
    approval: PromotionApproval | None,
    profile: AdapterProfile,
) -> AdapterProfile:
    candidate = CandidateChange(
        scope=PromotionScope.ROUTING_CONFIG,
        subject=pack_id,
        base_version=0,
        base_content_hash=base_hash,
        proposed_content_hash=proposed_hash,
        changed_refs=(f"packs/{pack_id}/",),
        author="human:builders-operator",
        evidence=EvaluationEvidence(
            evaluation_run_ids=("run-eval-1",),
            evaluator_versions={"builders-pack-gate": "v1"},
        ),
    )
    return registry.activate_pack_candidate(candidate, approval, profile)
