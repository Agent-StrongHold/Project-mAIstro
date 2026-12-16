"""Pack Refinery telemetry harvest (SPEC-121526-2cb5)."""

from __future__ import annotations

from dataclasses import dataclass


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
