"""Child-lane permission intersection (SPEC-121526-2cb5)."""

from __future__ import annotations

from maistro.security._types import PermissionTable


def intersect_permissions(parent: PermissionTable, lane: PermissionTable) -> PermissionTable:
    """Lane grants cannot exceed parent; union of keys, intersect role sets."""
    keys = set(parent) | set(lane)
    effective: PermissionTable = {}
    for tool_name in keys:
        parent_roles = parent.get(tool_name, frozenset())
        lane_roles = lane.get(tool_name, frozenset())
        if tool_name not in parent:
            effective[tool_name] = frozenset()
            continue
        if tool_name not in lane:
            effective[tool_name] = parent_roles
            continue
        effective[tool_name] = parent_roles & lane_roles
    return effective
