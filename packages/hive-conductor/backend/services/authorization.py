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
        # Opting in to a standing approval delegates the caller's approval
        # answers (D5); decline/revoke reduce authority and stay ungated.
        "/v1/standing-approvals/grants": "dags.write",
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
        # Referral credit settlement (#2723) is the engine-side commercial
        # ledger adapter: POST /settle mints a reward and POST /reverse debits
        # a settled balance from billing facts the caller posts, so only a
        # trusted billing operator may drive either mutation. The balance and
        # settlement-history GETs stay off this table and enforce owner-or-
        # operator in-route (routes/referrals.py), so a referrer can read
        # their own balance without holding billing.write.
        "/v1/referrals": "billing.write",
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


def _per_member_presentation_carveout(method: str, parts: list[str]) -> bool:
    """Whether this PUT/POST targets a per-member presentation surface.

    Home (#1048) and Project composition (#2556) are presentation surfaces
    whose routes re-resolve membership, the viewer write line and (for
    Projects) the canonical scope themselves. The app-level workspaces.write
    gate would refuse sessions that can already compose these surfaces and
    would let an app-level permission override the member boundary the
    services enforce, so both are carved out here — Attention dismiss (#1049)
    for the same posture.
    """
    if method not in {"PUT", "POST"} or len(parts) < 5 or parts[1] != "v1":
        return False
    if parts[2] != "workspaces":
        return False
    # Publishing a worksurface baseline (#2806, D1) replaces what every other
    # member sees, so it is not a per-member presentation write: it falls
    # through to the workspaces.write gate (permission_policy UI_MUTATIONS).
    if [part for part in parts if part][-2:] == ["views", "publish"]:
        return False
    return parts[4] == "home" or (
        len(parts) >= 7 and parts[4] == "projects" and parts[6] == "composition"
    )


def _interaction_remind_carveout(method: str, parts: list[str]) -> bool:
    """Whether this POST targets the idempotent interaction-reminder door.

    The route re-checks Workspace membership and Project `hitl.inspect`
    authority and re-reads canonical pending state before writing evidence, so
    the app-level workspaces.write gate would refuse sessions the interaction
    contract already authorizes — the same posture as Attention dismiss. No
    other interactions route is carved out: settlement/reassign/cancel stay
    on their canonical doors.
    """
    return (
        method == "POST"
        and len(parts) >= 8
        and parts[1] == "v1"
        and parts[2] == "workspaces"
        and parts[4] == "interactions"
        and parts[7] == "remind"
    )


def _attention_dismiss_carveout(method: str, parts: list[str]) -> bool:
    """Whether this POST/DELETE targets Attention's defer/dismiss preference."""
    return (
        method in {"POST", "DELETE"}
        and len(parts) >= 6
        and parts[1] == "v1"
        and parts[2] == "workspaces"
        and parts[4] == "attention"
        and parts[5] == "dismiss"
    )


def _knowledge_folder_carveout(method: str, parts: list[str]) -> bool:
    """Whether this write targets a Workspace knowledge folder (D2).

    Saving a source, managing a folder and linking a Goal by reference are
    per-member acts like a Home dismissal: `services.knowledge_folders`
    re-checks live membership (non-member 404) and the viewer write line on
    every call, and Warden-scans saved text. The app-level workspaces.write
    gate would demand task-scoped elevation for saving a link, so the
    `/knowledge/` sub-tree rides the same in-route posture as Home.
    """
    return (
        method in {"POST", "PATCH", "DELETE"}
        and len(parts) >= 6
        and parts[1] == "v1"
        and parts[2] == "workspaces"
        and parts[4] == "knowledge"
    )


def _in_route_member_carveout(method: str, parts: list[str]) -> bool:
    """POST carve-outs whose route re-checks membership/authority itself.

    Attention dismiss (#1049) is preference evidence gated by live membership;
    interaction reminders (#2722 A9) re-check Workspace membership and Project
    `hitl.inspect` authority and re-read canonical pending state before writing
    evidence. The app-level workspaces.write gate would refuse sessions those
    in-route gates already authorize, so both ride this carve-out — and no
    other interactions route does: settlement/reassign/cancel stay on their
    canonical doors.
    """
    return (
        _attention_dismiss_carveout(method, parts)
        or _interaction_remind_carveout(method, parts)
        or _knowledge_folder_carveout(method, parts)
    )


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
    # Per-member presentation surfaces: Home (#1048), Project composition
    # (#2556), and Attention dismiss (#1049) — see the helper. Attention
    # dismiss additionally covers POST/DELETE on its dismiss suffix.
    _parts = path.split("/")
    if _per_member_presentation_carveout(method, _parts):
        return None
    if _in_route_member_carveout(method, _parts):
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
