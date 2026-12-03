"""Canonical HTTP capability policy shared by middleware and the UI contract.

The browser may use this snapshot to hide or explain controls, but every
request still passes through ``required_permission`` in AuthMiddleware.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from maistro.identity import Principal

# One policy table for the HTTP boundary. Keep this importable without routes
# or middleware so the auth snapshot cannot create an alternate enforcement
# path through an import cycle.
PROTECTED_OPS: dict[str, dict[str, str]] = {
    "GET": {
        "/v1/harness": "harness.execute",
        "/v1/rsi": "rsi.execute",
        "/v1/evolution": "rsi.execute",
        "/v1/hitl": "dags.write",
        # Cross-principal RUM aggregate read-back (develop #1420); ingest
        # POST stays authenticated-only by design (ROUTE_EXEMPT in
        # scripts/check_enumerations.py records that reasoning).
        "/v1/rum": "rum.read",
    },
    "DELETE": {
        "/v1/settings": "config.delete",
        "/v1/agents": "agents.delete",
        "/v1/skills": "skills.delete",
        "/v1/mcp": "mcp.delete",
        "/v1/harness": "harness.execute",
        "/v1/containers": "containers.control",
        "/v1/credentials": "credentials.write",
        "/v1/dags": "dags.write",
        "/v1/schedules": "schedules.write",
        "/v1/workspaces": "workspaces.write",
        # Project onboarding wizard (#34 CONNECT); in-route ownership still applies.
        "/v1/projects": "projects.write",
    },
    "POST": {
        "/v1/settings": "config.write",
        "/v1/mcp": "mcp.write",
        "/v1/agents": "agents.write",
        "/v1/skills": "skills.write",
        "/v1/containers": "containers.control",
        "/v1/dags": "dags.write",
        "/v1/optimizer": "dags.write",
        "/v1/hitl": "dags.write",
        "/v1/schedules": "schedules.write",
        "/v1/workspaces": "workspaces.write",
        "/v1/evolution": "rsi.execute",
        # Chat workflow execution creates durable Run history and can invoke
        # mutating nodes through the shared approval capability (develop).
        "/v1/chat/workflows": "dags.write",
        "/v1/audit": "audit.write",
        "/v1/harness": "harness.execute",
        "/v1/rsi": "rsi.execute",
        # Scoring a Run is an evaluated-effect mutation, not a read (#2470):
        # the trigger launches a billed model call and writes the shared
        # improvement evidence the optimizer ranks on. It must never ride the
        # read permission Workspace membership grants, so POST carries its own
        # capability here while the verdict reads stay the #1174 in-route
        # Workspace-scoped read (the GET carve-out in required_permission).
        "/v1/eval-judge": "eval.score",
        # Resolution of a capability approval is an authority-bearing
        # decision with its own approver scope (develop); discovery and
        # provider configuration stay config writes. The more specific
        # prefix is listed first because matching is ordered startswith.
        "/v1/capabilities/approvals": "approvals.resolve",
        "/v1/capabilities": "config.write",
        # A credential test can send a draft API key to an operator-supplied
        # endpoint, so it is the same trust decision as saving the credential;
        # otherwise an ordinary session would gain an SSRF/probe primitive.
        "/v1/credentials": "credentials.write",
        # Provider activation uses the LiteLLM master key, mutates the global
        # model registry, and can trigger billed calls (SPEC-072726-3439).
        "/v1/providers": "config.write",
        # Project onboarding wizard (intake/scan/deploy). The external-build
        # webhook is carved out in required_permission — it authenticates via
        # EXTERNAL_BUILD_CALLBACK_TOKEN, not projects.write.
        "/v1/projects": "projects.write",
    },
    "PUT": {
        "/v1/settings": "config.write",
        "/v1/providers": "config.write",
        "/v1/mcp/servers": "mcp.write",
        "/v1/agents": "agents.write",
        "/v1/skills": "skills.write",
        "/v1/credentials": "credentials.write",
        "/v1/dags": "dags.write",
        "/v1/schedules": "schedules.write",
        "/v1/workspaces": "workspaces.write",
    },
    "PATCH": {
        "/v1/settings": "config.write",
        "/v1/mcp/servers": "mcp.write",
        "/v1/capabilities": "config.write",
        "/v1/skills": "skills.write",
        "/v1/workspaces": "workspaces.write",
    },
}

# These are the controls that have a named product surface. The permission is
# deliberately the same string as the HTTP table, not a frontend-only role.
SURFACE_POLICY: dict[str, dict[str, str | None]] = {
    "settings": {"permission": "config.write", "read_path": "/v1/settings"},
    "credentials": {"permission": "credentials.write", "read_path": "/v1/credentials"},
    "integrations": {"permission": "mcp.write", "read_path": "/v1/mcp/servers"},
    "rsi": {"permission": "rsi.execute", "read_path": "/v1/rsi/status"},
}


def required_permission(method: str, path: str) -> str | None:
    """Return the permission enforced for an HTTP method/path pair."""
    method = method.upper()
    if method == "POST" and path.rstrip("/") == "/v1/workspaces":
        return None
    # No URL-suffix carve-outs (#403): the former endswith("/invoke")
    # exemption granted any future route with that suffix a silent elevation
    # bypass decided purely by URL naming. Elevation binds only to the
    # capability identifiers registered above plus the named, reviewed
    # exceptions below; a path's spelling grants no authority.
    if path.endswith("/feedback"):
        return None
    # Workspace Home (#1048) and the shared composition runtime (#2554):
    # per-member presentation surface carve-out. Home writes and the
    # composition controls (Home granular regions, Project host
    # compositions) are preference state gated in-route by workspace
    # membership, the canonical Project tree (#38) and the viewer refusal —
    # the same posture, so a member who can already compose Home is not
    # asked for a global capability the route never needed. The shape
    # constraints keep this on composition paths only:
    #   /v1/workspaces/{id}/home/...                     (writes)
    #   /v1/workspaces/{id}/projects/{pid}/composition... (writes)
    _parts = path.split("/")
    if (
        method in {"PUT", "POST", "DELETE"}
        and len(_parts) >= 5
        and _parts[1] == "v1"
        and _parts[2] == "workspaces"
        and (
            _parts[4] == "home"
            or (_parts[4] == "projects" and len(_parts) >= 7 and _parts[6] == "composition")
        )
    ):
        return None
    # Workspace Attention (#1049): defer/dismiss is preference evidence on
    # the read projection — same posture as Home adaptive dismiss. Routes
    # require dags.write (matching GET /attention and /v1/hitl) and
    # membership themselves; a workspaces.write gate here would refuse
    # sessions that can already read Attention and answer HITL, and would
    # leave the route-level scope check unreachable.
    if (
        method in {"POST", "DELETE"}
        and len(_parts) >= 6
        and _parts[1] == "v1"
        and _parts[2] == "workspaces"
        and _parts[4] == "attention"
        and _parts[5] == "dismiss"
    ):
        return None
    if method == "GET" and (path == "/v1/dag-runs" or path.startswith("/v1/dag-runs/")):
        return None
    if method == "GET" and (path == "/v1/eval-judge" or path.startswith("/v1/eval-judge/")):
        return None
    # External build callback: shared-secret Bearer checked in the route body
    # (EXTERNAL_BUILD_CALLBACK_TOKEN), not a session projects.write grant.
    if method == "POST" and path.rstrip("/") == "/v1/projects/webhooks/external-build":
        return None
    for prefix, permission in PROTECTED_OPS.get(method, {}).items():
        if path.startswith(prefix):
            return permission
    return None


def principal_has_permission(user: Principal | Mapping[str, Any], permission: str) -> bool:
    """Mirror the middleware's effective grant check for contract responses."""
    if isinstance(user, Principal):
        return user.has_permission(permission)
    if user.get("role") == "admin":
        return True
    assigned = user.get("permissions", [])
    elevated = user.get("elevated_permissions", [])
    return permission in assigned and permission in elevated


def capability_snapshot(user: dict[str, Any]) -> dict[str, Any]:
    """Build a no-store, explainable snapshot for the authenticated principal."""
    assigned = sorted({str(value) for value in user.get("permissions", [])})
    elevated = sorted({str(value) for value in user.get("elevated_permissions", [])})
    is_admin = user.get("role") == "admin"
    permissions = sorted(set(assigned) | set(elevated))
    known = sorted(
        set(permissions)
        | {value for method in PROTECTED_OPS.values() for value in method.values()}
        | {
            value
            for surface in SURFACE_POLICY.values()
            if (value := surface.get("permission")) is not None
        }
    )
    capabilities = {
        permission: {
            "assigned": is_admin or permission in assigned,
            "elevated": is_admin or (permission in elevated and permission in assigned),
            "effective": is_admin or principal_has_permission(user, permission),
            "can_elevate": not is_admin and permission in assigned and permission not in elevated,
            "reason": (
                "admin role"
                if is_admin
                else "active elevation"
                if permission in elevated and permission in assigned
                else "assigned; self-elevation required"
                if permission in assigned
                else "permission not assigned"
            ),
        }
        for permission in known
    }
    surfaces = {
        name: {
            **definition,
            "effective": is_admin
            or (
                definition["permission"] is not None
                and principal_has_permission(user, str(definition["permission"]))
            ),
            "can_elevate": not is_admin
            and definition["permission"] in assigned
            and definition["permission"] not in elevated,
        }
        for name, definition in SURFACE_POLICY.items()
    }
    return {
        "version": "hive-http-capabilities-v1",
        "role": user.get("role", "user"),
        "assigned_permissions": assigned,
        "elevated_permissions": elevated,
        "effective_permissions": known if is_admin else sorted(set(assigned) & set(elevated)),
        "elevated_tasks": list(user.get("elevated_tasks", [])),
        "elevated_task_expiries": dict(user.get("elevated_task_expiries", {})),
        "capabilities": capabilities,
        "surfaces": surfaces,
    }
