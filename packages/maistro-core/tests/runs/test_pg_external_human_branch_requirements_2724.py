"""#2724: real-PG independent-progress requirement, not certification coverage.

Both parameters are executable requirements on real PostgreSQL: the one-hop
sibling is a control, the multi-hop chain is the requirement itself — a ready
independent branch must finish while the external human pause is unanswered,
not merely after settlement. The shared probe uses that suite's independently
pooled canonical PG stores, not a new authority. See the inventory note for the
exact evidence boundary.
"""

from __future__ import annotations

import pytest

from .test_pg_external_settlement_replicas import (
    _check_external_human_branch_progress,
    _Replica,
)
from .test_pg_external_settlement_replicas import replicas as replicas

pytestmark = [pytest.mark.contract("behavioral")]


@pytest.mark.parametrize(
    "branch_depth",
    [
        pytest.param(1, id="single-hop-control"),
        pytest.param(3, id="multi-hop-requirement"),
    ],
)
async def test_external_human_independent_branch_progress_survives_peer_settlement(
    replicas: tuple[_Replica, _Replica, str], branch_depth: int
) -> None:
    """An independent three-hop branch must finish before the external human answers."""
    await _check_external_human_branch_progress(replicas, branch_depth)
