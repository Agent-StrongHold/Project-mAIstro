"""maistro-factory: the productized multi-agent build system contracts (#2625).

The canonical product term is ``maistro-factory`` (owner naming decision,
2026-12-02, issue #2625). The four fleet concepts become modules of this
featureset, per the owner taxonomy comment:

- **Factory** — the user-facing featureset: workspace-scoped multi-agent
  build orchestration (product slices land here over time).
- **Fleet** — the live operational agents building maistro. Behavioral
  reference only: never imported as product code.
- **Fleet tooling** — control-plane mechanics graduated into these contract
  modules: certification gates, dependency verification, completion
  measurement, provider binding provisioning, ledger reconciliation.
- **Fleet comms** — the owner relay/escalation coordination surface
  (graduates separately, see issue #2627).

This package currently ships the machine contracts the fleet's scars force
(#2625 scars 1-5): pure predicates over evidence records, no runtime wiring
and no competing execution authority. Canonical execution remains
``Goal -> Graph -> Run -> NodeRun -> Attempt``; the factory reads evidence
produced by that spine and never schedules, owns, or replays it.
"""

from __future__ import annotations

from maistro.factory.bindings import FamilyBinding, binding_is_provisionable
from maistro.factory.certification import (
    AdversarialVerify,
    CertificationClaim,
    ContractReplay,
    certify,
)
from maistro.factory.completion import (
    COMPLETE_FINISH_REASON,
    EvalOutcome,
    outcome_is_complete,
    quality_rank,
    total_cost,
)
from maistro.factory.dependency_gates import (
    DependencyClaim,
    LandingRecord,
    gate_is_satisfied,
    prose_only_claim,
)
from maistro.factory.ledger_reconcile import (
    ClosureRecord,
    MergeRecord,
    unclosed_merges,
)
from maistro.factory.pack_lanes import (
    PackLane,
    PackLaneBudget,
    PackLaneReceipt,
    PackLaneSpec,
    create_pack_lane,
)
from maistro.factory.promotion import (
    PREFERRED_TIER,
    PROMOTION_TIERS,
    AdversarialReviewRecord,
    EvidenceBundle,
    ScoreEntry,
    evidence_bundle_is_complete,
    promote_pack,
    review_is_recorded,
)
from maistro.factory.verdicts import Verdict

__all__ = [
    "COMPLETE_FINISH_REASON",
    "PREFERRED_TIER",
    "PROMOTION_TIERS",
    "AdversarialReviewRecord",
    "AdversarialVerify",
    "CertificationClaim",
    "ClosureRecord",
    "ContractReplay",
    "DependencyClaim",
    "EvalOutcome",
    "EvidenceBundle",
    "FamilyBinding",
    "LandingRecord",
    "MergeRecord",
    "PackLane",
    "PackLaneBudget",
    "PackLaneReceipt",
    "PackLaneSpec",
    "ScoreEntry",
    "Verdict",
    "binding_is_provisionable",
    "certify",
    "create_pack_lane",
    "evidence_bundle_is_complete",
    "gate_is_satisfied",
    "outcome_is_complete",
    "promote_pack",
    "prose_only_claim",
    "quality_rank",
    "review_is_recorded",
    "total_cost",
    "unclosed_merges",
]
