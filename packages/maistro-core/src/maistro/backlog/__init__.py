"""Canonical Workspace BacklogItem work-source (#82).

BacklogItem is portfolio/work-source/acceptance/control-plane state -- not a
Goal, not a scheduler, and not RSI infrastructure. See ``model.py`` for the
boundary statement and ``store.py`` for the one contract all three backends
(memory, SQLite, PostgreSQL) implement.
"""

from maistro.backlog.model import (
    BacklogClaim,
    BacklogClaimError,
    BacklogClosure,
    BacklogClosureError,
    BacklogEvent,
    BacklogEventKind,
    BacklogItem,
    BacklogItemNotFound,
    BacklogItemStatus,
    BacklogOrigin,
    BacklogVersionConflict,
)
from maistro.backlog.prereq_gate import (
    InMemoryPrereqGate,
    PrereqGateStore,
    PrereqWait,
    PrereqWaitError,
    StaleWaiterRefused,
    SupersededGoalFenced,
    WakeAlreadyDelivered,
    WakeFanout,
)
from maistro.backlog.prereq_gate_pg import PgPrereqGate
from maistro.backlog.prereq_gate_sqlite import SqlitePrereqGate
from maistro.backlog.prerequisites import (
    CombinedVerification,
    LaneDirective,
    LaneOutput,
    PrerequisiteCoordinator,
    PrerequisiteDedupeError,
    PrerequisiteOutcome,
    PrerequisiteRequest,
    SeamConflict,
    SeamContract,
    coordinate_lanes,
    prerequisite_item_id,
    prerequisite_tag,
    route_repair,
    scope_key,
    verify_complementary,
)
from maistro.backlog.store import (
    DEFAULT_LEASE_SECONDS,
    UNSET,
    BacklogStore,
    InMemoryBacklogStore,
)

__all__ = [
    "DEFAULT_LEASE_SECONDS",
    "UNSET",
    "BacklogClaim",
    "BacklogClaimError",
    "BacklogClosure",
    "BacklogClosureError",
    "BacklogEvent",
    "BacklogEventKind",
    "BacklogItem",
    "BacklogItemNotFound",
    "BacklogItemStatus",
    "BacklogOrigin",
    "BacklogStore",
    "BacklogVersionConflict",
    "CombinedVerification",
    "InMemoryBacklogStore",
    "InMemoryPrereqGate",
    "LaneDirective",
    "LaneOutput",
    "PgPrereqGate",
    "PrereqGateStore",
    "PrereqWait",
    "PrereqWaitError",
    "PrerequisiteCoordinator",
    "PrerequisiteDedupeError",
    "PrerequisiteOutcome",
    "PrerequisiteRequest",
    "SeamConflict",
    "SeamContract",
    "SqlitePrereqGate",
    "StaleWaiterRefused",
    "SupersededGoalFenced",
    "WakeAlreadyDelivered",
    "WakeFanout",
    "coordinate_lanes",
    "prerequisite_item_id",
    "prerequisite_tag",
    "route_repair",
    "scope_key",
    "verify_complementary",
]
