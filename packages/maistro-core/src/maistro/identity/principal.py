"""Canonical HTTP request principal (Workspace cutover P0.1 / ADR-068).

Every authenticated HTTP boundary must construct and pass this type instead of
a dict-shaped ``request.state.user``. Crypto identity (BIP39 seed, agent DID)
lives in sibling modules under ``maistro.identity``; this module is the
cross-service actor on an API request.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


def _frozenset_str(value: object | None) -> frozenset[str]:
    if isinstance(value, (list, tuple, set, frozenset)):
        return frozenset(str(item) for item in value)
    return frozenset()


# Issue #1790 correction 2 refers to this helper as ``_string_set``; keep both
# names so the suggested symbol exists without breaking the landed spelling.
_string_set = _frozenset_str


def _roles_from_user(user: Mapping[str, Any]) -> frozenset[str]:
    role = user.get("role")
    if role is not None:
        return frozenset({str(role)})
    return _frozenset_str(user.get("roles"))


def _workspace_ids_from_user(user: Mapping[str, Any]) -> frozenset[str]:
    raw = user.get("workspace_ids") or user.get("workspaces")
    return _frozenset_str(raw)


def _task_grants_from_user(user: Mapping[str, Any]) -> tuple[tuple[str, frozenset[str]], ...]:
    raw = user.get("elevated_task_grants")
    if not isinstance(raw, Mapping):
        return ()
    entries: list[tuple[str, frozenset[str]]] = []
    for task_id, perms in raw.items():
        if isinstance(task_id, str) and task_id.strip():
            entries.append((task_id.strip(), _frozenset_str(perms)))
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class Principal:
    """One principal crosses each service boundary (P0.1 / AC-P1)."""

    user_id: str
    roles: frozenset[str] = frozenset()
    scopes: frozenset[str] = frozenset()
    workspace_ids: frozenset[str] = frozenset()
    org_id: str | None = None
    team_ids: frozenset[str] = frozenset()
    username: str | None = None
    permissions: frozenset[str] = frozenset()
    elevated_permissions: frozenset[str] = frozenset()
    elevated_task_grants: tuple[tuple[str, frozenset[str]], ...] = ()

    @property
    def primary_role(self) -> str | None:
        if not self.roles:
            return None
        return next(iter(sorted(self.roles)))

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles

    def actor_id(self) -> str:
        """Stable principal identifier for ownership checks and audit."""
        return self.user_id or (self.username or "")

    def audit_label(self) -> str:
        """Human-readable principal label for audit entries."""
        return self.username or self.user_id or "unverified"

    def has_permission(self, perm: str, *, task_id: str | None = None) -> bool:
        """Task-scoped elevation: perm must be granted and currently elevated.

        # SECURITY-REVIEW: When ``task_id`` is provided (#1239), only an active
        # grant bound to that exact ``task_id`` authorizes the call — flattened
        # session-wide permissions are never consulted.
        """
        if self.is_admin:
            return True
        if perm not in self.permissions:
            return False
        if task_id is not None:
            normalized = task_id.strip()
            if not normalized:
                return False
            return any(
                grant_task_id == normalized and perm in grant_perms
                for grant_task_id, grant_perms in self.elevated_task_grants
            )
        return perm in self.elevated_permissions

    @classmethod
    def from_legacy_dict(cls, user: Mapping[str, Any]) -> Principal:
        """Bridge hive session dicts during cutover migration."""
        user_id = str(user.get("id") or user.get("user_id") or "")
        org_id = user.get("org_id")
        username = user.get("username")
        return cls(
            user_id=user_id,
            roles=_roles_from_user(user),
            scopes=_frozenset_str(user.get("scopes")),
            workspace_ids=_workspace_ids_from_user(user),
            org_id=str(org_id) if org_id is not None else None,
            team_ids=_frozenset_str(user.get("team_ids")),
            username=str(username) if username is not None else None,
            permissions=_frozenset_str(user.get("permissions")),
            elevated_permissions=_frozenset_str(user.get("elevated_permissions")),
            elevated_task_grants=_task_grants_from_user(user),
        )

    def to_legacy_dict(self) -> dict[str, Any]:
        """Temporary adapter for code not yet migrated off dict principals."""
        payload: dict[str, Any] = {"id": self.user_id, "roles": sorted(self.roles)}
        for key, value in (
            ("role", self.primary_role),
            ("username", self.username),
            ("org_id", self.org_id),
        ):
            if value is not None:
                payload[key] = value
        for key, values in (
            ("scopes", self.scopes),
            ("workspace_ids", self.workspace_ids),
            ("team_ids", self.team_ids),
            ("permissions", self.permissions),
            ("elevated_permissions", self.elevated_permissions),
        ):
            if values:
                payload[key] = sorted(values)
        if self.elevated_task_grants:
            payload["elevated_task_grants"] = {
                task_id: sorted(perms) for task_id, perms in self.elevated_task_grants
            }
        return payload
