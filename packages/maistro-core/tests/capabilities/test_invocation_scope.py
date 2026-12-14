"""Invocation identity discriminates graph effects from effects on a Run."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from maistro.capabilities.binding import ResolvedBinding
from maistro.capabilities.invocation import Invocation, NodeInvocationScope, RunInvocationScope


@pytest.fixture
def node_invocation() -> Invocation:
    timestamp = datetime(2026, 1, 1, tzinfo=UTC)
    return Invocation(
        invocation_id="i",
        run_id="r",
        node_run_id="n",
        attempt_id="a",
        binding=ResolvedBinding(
            binding_id="b",
            workspace_id="w",
            project_id="p",
            capability="c",
            provider_name="provider",
            provider_trust_tier="trusted",
            resolved_at=timestamp,
        ),
        effect_key="e",
        created_at=timestamp,
    )


def test_node_scope_preserves_legacy_serialization(node_invocation: Invocation) -> None:
    old_json = (
        '{"invocation_id":"i","run_id":"r","node_run_id":"n","attempt_id":"a",'
        '"workspace_id":"w","project_id":"p","actor_id":"","binding":'
        '{"binding_id":"b","workspace_id":"w","project_id":"p","node_id":"",'
        '"capability":"c","provider_name":"provider","provider_trust_tier":"trusted",'
        '"enabled":true,"config":{},"credential_refs":[],"policy_refs":[],'
        '"resolved_at":"2026-01-01T00:00:00Z"},"effect_key":"e","effect_scope":"",'
        '"status":"created","request":null,"result":null,"expected_effect":null,'
        '"usage":null,"error":null,"reconciliation_history":[],"revision":0,'
        '"dispatch_active":false,"created_at":"2026-01-01T00:00:00Z",'
        '"started_at":null,"finished_at":null}'
    )
    assert node_invocation.model_dump_json() == old_json
    restored = Invocation.model_validate_json(old_json)
    assert restored.model_dump_json() == old_json
    assert isinstance(restored.scope, NodeInvocationScope)


def test_run_scope_round_trip(node_invocation: Invocation) -> None:
    data = json.loads(node_invocation.model_dump_json())
    data.update(scope_kind="run", node_run_id=None, attempt_id=None, effect_scope="run:r:e")
    invocation = Invocation.model_validate(data)
    assert isinstance(invocation.scope, RunInvocationScope)
    assert Invocation.model_validate_json(invocation.model_dump_json()) == invocation


@pytest.mark.parametrize(
    "changes",
    [
        {"node_run_id": None},
        {"attempt_id": None},
        {"scope_kind": "run", "node_run_id": "n", "attempt_id": "a"},
        {"scope_kind": "run", "run_id": "", "node_run_id": None, "attempt_id": None},
    ],
)
def test_invocation_scope_rejects_invalid_shape(
    node_invocation: Invocation, changes: dict[str, object]
) -> None:
    data = json.loads(node_invocation.model_dump_json())
    data.update(changes)
    with pytest.raises(ValidationError):
        Invocation.model_validate(data)
