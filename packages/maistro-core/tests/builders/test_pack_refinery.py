"""Pack Refinery and governed activation (SPEC-121526-2cb5)."""

from __future__ import annotations

import pytest

from maistro.builders.packs.compile import compile_pack
from maistro.builders.packs.refinery import PackTelemetryBatch, harvest_pack_proposals
from maistro.builders.packs.registry import (
    ModelPackRegistry,
    PackActivationError,
    activate_pack_candidate,
)
from maistro.builders.packs.schema import ModelPackManifest, PackTrust
from maistro.governance.promotion import PromotionApproval


def _profile():
    manifest = ModelPackManifest.model_validate(
        {
            "id": "demo-pack",
            "trust": PackTrust.VERIFIED.value,
            "sections": {"main": "p.md"},
        }
    )
    return compile_pack(manifest, files={"p.md": "system"})


@pytest.mark.ac("SPEC-121526-2cb5/AC-11")
def test_refinery_emits_edit_format_proposal_on_human_edits() -> None:
    batch = PackTelemetryBatch(
        permission_denies=0,
        human_edits_after_agent=2,
        compaction_events=0,
        routing_anomalies=0,
    )
    proposals = harvest_pack_proposals(batch, pack_id="demo-pack")
    assert any("edit-format.md" in p.diff for p in proposals)
    assert all(p.pack_id == "demo-pack" for p in proposals)


@pytest.mark.ac("SPEC-121526-2cb5/AC-11")
def test_refinery_silent_when_no_signals() -> None:
    batch = PackTelemetryBatch(0, 0, 0, 0)
    assert harvest_pack_proposals(batch, pack_id="x") == []


@pytest.mark.ac("SPEC-121526-2cb5/AC-12")
def test_activation_without_approval_refuses() -> None:
    registry = ModelPackRegistry()
    profile = _profile()
    with pytest.raises(PackActivationError, match="approval required"):
        activate_pack_candidate(
            registry,
            pack_id="demo-pack",
            base_hash="base",
            proposed_hash=profile.cache_key,
            approval=None,
            profile=profile,
        )
    assert registry.get("demo-pack") is None


@pytest.mark.ac("SPEC-121526-2cb5/AC-12")
def test_activation_with_approval_records_pack() -> None:
    registry = ModelPackRegistry()
    profile = _profile()
    approval = PromotionApproval(
        approver="operator-1",
        reason="eval gate passed on local harness",
        policy_id="builders-pack-eval",
    )
    activate_pack_candidate(
        registry,
        pack_id="demo-pack",
        base_hash="base000000000000000000000000000000",
        proposed_hash=profile.cache_key,
        approval=approval,
        profile=profile,
    )
    assert registry.get("demo-pack") is profile
