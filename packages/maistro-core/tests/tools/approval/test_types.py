"""Contract tests for maistro.tools.approval.types."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, is_dataclass

import pytest

from maistro.tools.approval.types import ApprovalDecision, Impact, Threshold


def test_approval_types_are_frozen_dataclasses() -> None:
    assert is_dataclass(ApprovalDecision)
    assert is_dataclass(Impact)
    assert is_dataclass(Threshold)

    dec = ApprovalDecision(
        task_id="t1",
        target="call",
        outcome="approved",
        latency_ms=12,
        decided_by="user",
    )
    with pytest.raises(FrozenInstanceError):
        dec.outcome = "denied"  # type: ignore[misc]

    imp = Impact(dimension="cost", value=2.5)
    assert imp.dimension == "cost"
    assert imp.value == 2.5
    with pytest.raises(FrozenInstanceError):
        imp.value = 3.0  # type: ignore[misc]

    thr = Threshold(dimension="cost", gt=1.0)
    assert thr.dimension == "cost"
    assert thr.gt == 1.0
    with pytest.raises(FrozenInstanceError):
        thr.gt = 2.0  # type: ignore[misc]
