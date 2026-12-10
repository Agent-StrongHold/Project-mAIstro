"""#2724: real-PG independent-progress requirement, not certification coverage.

Keep expected failures separate from the citable positive settlement suite.
The shared probe uses that suite's independently pooled canonical PG stores,
not a new authority. See the inventory note for the exact evidence boundary.
"""

from __future__ import annotations

import pytest

from .test_pg_external_settlement_replicas import (
    _check_external_human_branch_progress,
    _IndependentBranchBlocked,
    _Replica,
)
from .test_pg_external_settlement_replicas import replicas as replicas

pytestmark = [pytest.mark.contract("behavioral")]


@pytest.mark.parametrize(
    "branch_depth",
    [
        pytest.param(1, id="single-hop-control"),
        pytest.param(
            3,
            id="multi-hop-requirement",
            marks=pytest.mark.xfail(
                strict=True,
                raises=_IndependentBranchBlocked,
                reason="A8 (#2721): a human pause defers independent routed successors",
            ),
        ),
    ],
)
async def test_external_human_independent_branch_progress_survives_peer_settlement(
    replicas: tuple[_Replica, _Replica, str], branch_depth: int
) -> None:
    """An independent three-hop branch must finish before the external human answers."""
    await _check_external_human_branch_progress(replicas, branch_depth)
