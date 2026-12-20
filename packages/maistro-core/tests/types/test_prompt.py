"""Contract tests for maistro.types.prompt."""

from __future__ import annotations

from dataclasses import is_dataclass
from datetime import datetime

from maistro.types.prompt import ApprovalRequest


def test_approval_request_dataclass_contract() -> None:
    assert is_dataclass(ApprovalRequest)
    req = ApprovalRequest(prompt_name="welcome", version=2, requested_by="alice")
    assert req.prompt_name == "welcome"
    assert req.version == 2
    assert req.requested_by == "alice"
    assert req.notes == ""
    assert req.status == "pending"
    assert req.reviewed_by == ""
    assert req.review_notes == ""
    assert isinstance(req.created_at, datetime)
    assert req.reviewed_at is None
