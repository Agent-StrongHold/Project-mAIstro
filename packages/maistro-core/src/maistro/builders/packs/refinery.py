"""Pack Refinery telemetry harvest (SPEC-121526-2cb5)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from maistro.builders.retro import AttemptRetro, retro_telemetry_counts
from maistro.governance.shadow import ShadowAgreementStats


@dataclass(frozen=True)
class PackTelemetryBatch:
    permission_denies: int
    human_edits_after_agent: int
    compaction_events: int
    routing_anomalies: int


@dataclass(frozen=True)
class PackDiffProposal:
    pack_id: str
    diff: str
    derived_from: tuple[str, ...]


def build_pack_telemetry_batch(
    retros: Sequence[AttemptRetro],
    *,
    permission_denies: int = 0,
    compaction_events: int = 0,
    shadow_stats: Sequence[ShadowAgreementStats] = (),
) -> PackTelemetryBatch:
    """Aggregate Attempt retrospectives and ShadowRecorder stats into a PackTelemetryBatch."""
    counts = retro_telemetry_counts(retros)
    shadow_anomalies = sum(
        max(max(0, stat.total - stat.agree), max(0, stat.candidate_errors)) for stat in shadow_stats
    )
    return PackTelemetryBatch(
        permission_denies=max(0, permission_denies),
        human_edits_after_agent=counts["edit_format_signals"],
        compaction_events=max(0, compaction_events),
        routing_anomalies=(counts["decode_signals"] + counts["timeout_signals"] + shadow_anomalies),
    )


def harvest_pack_proposals_from_retros(
    retros: Sequence[AttemptRetro],
    *,
    pack_id: str,
    permission_denies: int = 0,
    compaction_events: int = 0,
    shadow_stats: Sequence[ShadowAgreementStats] = (),
) -> list[PackDiffProposal]:
    """Harvest PackDiffProposals directly from Attempt retros and shadow-agreement stats."""
    batch = build_pack_telemetry_batch(
        retros,
        permission_denies=permission_denies,
        compaction_events=compaction_events,
        shadow_stats=shadow_stats,
    )
    return harvest_pack_proposals(batch, pack_id=pack_id)


def harvest_pack_proposals(
    batch: PackTelemetryBatch,
    *,
    pack_id: str,
) -> list[PackDiffProposal]:
    proposals: list[PackDiffProposal] = []
    if batch.permission_denies > 0:
        proposals.append(
            PackDiffProposal(
                pack_id=pack_id,
                diff=(
                    "--- a/prompt/tool-permissions.md\n+++ b/prompt/tool-permissions.md\n"
                    f"@@ -1 +1 @@\n-denies: 0\n+denies: {batch.permission_denies}\n"
                ),
                derived_from=("session-jsonl",),
            )
        )
    if batch.human_edits_after_agent > 0:
        proposals.append(
            PackDiffProposal(
                pack_id=pack_id,
                diff=(
                    "--- a/prompt/edit-format.md\n+++ b/prompt/edit-format.md\n"
                    f"@@ -1 +1 @@\n-human_edits: 0\n+human_edits: {batch.human_edits_after_agent}\n"
                ),
                derived_from=("session-jsonl",),
            )
        )
    if batch.compaction_events > 0:
        proposals.append(
            PackDiffProposal(
                pack_id=pack_id,
                diff=(
                    "--- a/context/budget.md\n+++ b/context/budget.md\n"
                    f"@@ -1 +1 @@\n-compactions: 0\n+compactions: {batch.compaction_events}\n"
                ),
                derived_from=("session-jsonl",),
            )
        )
    if batch.routing_anomalies > 0:
        proposals.append(
            PackDiffProposal(
                pack_id=pack_id,
                diff=(
                    "--- a/routing/decision-adapter.md\n+++ b/routing/decision-adapter.md\n"
                    f"@@ -1 +1 @@\n-anomalies: 0\n+anomalies: {batch.routing_anomalies}\n"
                ),
                derived_from=("routing-audit",),
            )
        )
    return proposals
