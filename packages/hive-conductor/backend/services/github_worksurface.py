"""Project-scoped GitHub `issue -> PR -> checks` worksurface service (#2808).

Bridges canonical Project scope (`services.project_composition`), encrypted
per-user credentials (`services.user_credentials`), and the governed read-only
GitHub tool boundary (`maistro.tools.git.github_worksurface`).

Security and truthfulness guarantees:
- Immutable repo identity is resolved through the Project's authorized binding,
  never from a user-provided URL alone.
- Authorization is verified before every upstream fetch and verified a second
  time before returning the payload (fail closed on mid-flight revocation).
- Cache keys include `(workspace_id, project_id, user_id, repo_full_name, selector)`
  so no cross-Project or cross-principal data can ever leak.
- Head-SHA changes invalidate cached checks and quarantine late responses for
  older heads; zero checks report `no_checks`, never `passing`.
- Provider truth is explicitly tagged (`provider_truth="github"`) separately
  from local Goal/Run truth.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import logging
import os
import re
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
import stores
from pydantic import BaseModel, ConfigDict, Field
from routes.audit import log_audit

from maistro.tools.git.github_worksurface import (
    DEFAULT_GITHUB_API_BASE,
    DEFAULT_GITHUB_WEB_BASE,
    GitHubChecksSummary,
    GitHubErrorKind,
    GitHubLinkedPR,
    GitHubWorksurfaceReadError,
    fetch_issue_linked_prs,
    fetch_issues,
    fetch_pr_checks,
    fetch_pull_request,
    fetch_repository,
    parse_repo_full_name,
)
from services import home_layouts, project_composition
from services import user_credentials as cred_svc
from services.home_layouts import HomeRegion
from services.model_store import JsonStore
from services.tool_primitives import ToolCallContext, ToolCredentialResolver

logger = logging.getLogger("hive.github_worksurface")

BINDING_STORE_NAME = "project_github_bindings"
binding_store: JsonStore = stores.register_json_store(JsonStore(BINDING_STORE_NAME))

GITHUB_PROVIDER_IDS: tuple[str, ...] = ("github", "github_enterprise")
GITHUB_WIDGET_MODULES: frozenset[str] = frozenset(
    {"github-issues", "github-change-inspector", "github-checks"}
)

_CACHE_TTL_SECONDS = 30.0
_MAX_SEEN_DELIVERIES = 2048

_WRITE_INTENT_RE = re.compile(
    r"\b(?:merge|close|reopen|approve|push|force[- ]push|delete|create\s+pr|open\s+pr|comment|label|assign)\b",
    re.IGNORECASE,
)
_CHECKS_INTENT_RE = re.compile(r"\b(?:check|checks|ci|failing|failed|job|status)\b", re.IGNORECASE)
_PR_INTENT_RE = re.compile(
    r"\b(?:pr|prs|pull\s+request|pull\s+requests|diff|change|changes|linked)\b", re.IGNORECASE
)
_ISSUE_NUM_RE = re.compile(r"(?:issue\s*#?|#)(\d+)\b", re.IGNORECASE)
_PR_NUM_RE = re.compile(r"(?:pr\s*#?|pull\s*#?)(\d+)\b", re.IGNORECASE)


class WriteIntentRefused(PermissionError):
    """Raised when a read-only worksurface request asks for a mutating GitHub action."""


class ProjectGitHubBinding(BaseModel):
    """Durable authorized repository binding for one Project."""

    model_config = ConfigDict(extra="forbid")

    workspace_id: str
    project_id: str
    repo_full_name: str
    repo_id: int | None = None
    web_url: str
    default_branch: str | None = None
    bound_by: str
    bound_at: str
    verified: bool = False


class WorksurfaceProjection(BaseModel):
    """Truthful read projection returned to the worksurface UI and widget-data doors."""

    model_config = ConfigDict(extra="forbid")

    provider_truth: Literal["github"] = "github"
    workspace_id: str
    project_id: str
    status: Literal[
        "ok",
        "empty",
        "unconfigured",
        "unbound_source",
        "disconnected_credential",
        "restricted_object",
        "rate_limited",
        "timeout",
        "network_error",
        "stale_head_quarantined",
    ]
    error_kind: GitHubErrorKind | None = None
    reason: str | None = None
    retry_after_seconds: int | None = None
    rate_limit_reset_at: str | None = None
    stale: bool = False
    observed_at: str
    correlation_id: str
    audit_ref: str
    binding: ProjectGitHubBinding | None = None
    issues: list[dict[str, Any]] = Field(default_factory=list)
    selected_issue: dict[str, Any] | None = None
    linked_prs: list[dict[str, Any]] = Field(default_factory=list)
    selected_pr: dict[str, Any] | None = None
    checks: dict[str, Any] | None = None
    pagination: dict[str, Any] = Field(default_factory=dict)


@dataclass
class _ScopedCacheEntry:
    stored_at: float
    head_generation: int
    payload: WorksurfaceProjection


@dataclass
class _HeadTracker:
    head_sha: str
    generation: int


_scoped_cache: dict[tuple[str, str, str, str, str], _ScopedCacheEntry] = {}
_head_trackers: dict[tuple[str, str, int], _HeadTracker] = {}
_project_generations: dict[tuple[str, str], int] = {}
_seen_deliveries: set[str] = set()
_seen_delivery_order: deque[str] = deque()


def _binding_key(workspace_id: str, project_id: str) -> str:
    for name, value in (("workspace_id", workspace_id), ("project_id", project_id)):
        if not isinstance(value, str) or not value.strip() or ":" in value:
            raise ValueError(f"{name} must be a non-empty id without ':'")
    return f"{workspace_id}:{project_id}"


def _api_base() -> str:
    return (os.environ.get("GITHUB_API_BASE") or DEFAULT_GITHUB_API_BASE).rstrip("/")


def _web_base() -> str:
    return (os.environ.get("GITHUB_WEB_BASE") or DEFAULT_GITHUB_WEB_BASE).rstrip("/")


def _single_user_github_env_enabled(user_id: str) -> bool:
    """Gate process-wide `GITHUB_TOKEN` env fallback to explicit single-user dev mode."""
    if os.environ.get("GITHUB_SINGLE_USER_MODE", "").strip().lower() not in {"1", "true", "yes"}:
        return False
    principals = tuple(stores.users.keys())
    return len(principals) <= 1 and (not principals or user_id in principals)


def _resolve_user_github_token(user_id: str) -> str | None:
    """Resolve the caller's own encrypted GitHub credential (never pooled across users)."""
    store = cred_svc.get_credential_store()
    if store is not None:
        resolver = ToolCredentialResolver(store)
        secret = resolver.first_secret(
            ToolCallContext(user_id),
            GITHUB_PROVIDER_IDS,
            include_dev_fallback=False,
        )
        if secret:
            return secret
    if _single_user_github_env_enabled(user_id):
        env_token = os.environ.get("GITHUB_TOKEN") or ""
        return env_token.strip() or None
    return None


def _audit(
    action: str,
    user_id: str,
    *,
    workspace_id: str,
    project_id: str,
    correlation_id: str,
    repo_full_name: str | None = None,
    status: str = "ok",
    extra: dict[str, Any] | None = None,
) -> str:
    audit_ref = f"gh-{correlation_id[:16]}"
    detail: dict[str, Any] = {
        "correlation_id": correlation_id,
        "audit_ref": audit_ref,
        "workspace_id": workspace_id,
        "project_id": project_id,
        "repo_full_name": repo_full_name,
        "status": status,
    }
    if extra:
        detail.update(extra)
    log_audit(action, user_id, target=f"{workspace_id}:{project_id}", detail=detail)
    return audit_ref


def _purge_project_cache(workspace_id: str, project_id: str) -> int:
    """Drop every cached projection for `(workspace_id, project_id)`."""
    removed = 0
    for key in list(_scoped_cache.keys()):
        if key[0] == workspace_id and key[1] == project_id:
            _scoped_cache.pop(key, None)
            removed += 1
    _project_generations[(workspace_id, project_id)] = (
        _project_generations.get((workspace_id, project_id), 0) + 1
    )
    return removed


def get_project_binding(workspace_id: str, project_id: str) -> ProjectGitHubBinding | None:
    """Read the durable GitHub repository binding for one Project, or `None`."""
    raw = binding_store.get(_binding_key(workspace_id, project_id))
    if not isinstance(raw, dict):
        return None
    try:
        return ProjectGitHubBinding.model_validate(raw)
    except Exception:
        return None


async def bind_project_repo(
    user_id: str,
    workspace_id: str,
    project_id: str,
    repo_full_name: str,
    *,
    verify_remote: bool = True,
    correlation_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> ProjectGitHubBinding:
    """Bind an authorized GitHub repository (`owner/name`) to one Project."""
    _project, can_write = await project_composition.authorize_composition(
        user_id, workspace_id, project_id
    )
    if not can_write:
        raise PermissionError("read-only Workspace members cannot bind a GitHub repository")
    owner, name = parse_repo_full_name(repo_full_name)
    canonical_name = f"{owner}/{name}"
    corr = correlation_id or uuid.uuid4().hex
    web_base = _web_base()

    repo_id: int | None = None
    default_branch: str | None = None
    web_url = f"{web_base}/{canonical_name}"
    verified = False

    token = _resolve_user_github_token(user_id)
    if verify_remote and token:
        identity = await fetch_repository(
            canonical_name,
            token=token,
            api_base=_api_base(),
            web_base=web_base,
            client=client,
        )
        repo_id = identity.repo_id
        canonical_name = identity.full_name
        web_url = identity.web_url
        default_branch = identity.default_branch
        verified = True

    binding = ProjectGitHubBinding(
        workspace_id=workspace_id,
        project_id=project_id,
        repo_full_name=canonical_name,
        repo_id=repo_id,
        web_url=web_url,
        default_branch=default_branch,
        bound_by=user_id,
        bound_at=datetime.now(UTC).isoformat(),
        verified=verified,
    )
    binding_store[_binding_key(workspace_id, project_id)] = binding.model_dump(mode="json")
    _purge_project_cache(workspace_id, project_id)
    _audit(
        "github_worksurface.bind",
        user_id,
        workspace_id=workspace_id,
        project_id=project_id,
        correlation_id=corr,
        repo_full_name=canonical_name,
        extra={"repo_id": repo_id, "verified": verified},
    )
    return binding


async def revoke_project_binding(
    user_id: str,
    workspace_id: str,
    project_id: str,
    *,
    correlation_id: str | None = None,
) -> bool:
    """Revoke a Project's GitHub binding and immediately purge its cached state."""
    _project, can_write = await project_composition.authorize_composition(
        user_id, workspace_id, project_id
    )
    if not can_write:
        raise PermissionError("read-only Workspace members cannot revoke a GitHub binding")
    key = _binding_key(workspace_id, project_id)
    existing = binding_store.pop(key, None)
    _purge_project_cache(workspace_id, project_id)
    for head_key in list(_head_trackers.keys()):
        if head_key[0] == workspace_id and head_key[1] == project_id:
            _head_trackers.pop(head_key, None)
    corr = correlation_id or uuid.uuid4().hex
    _audit(
        "github_worksurface.unbind",
        user_id,
        workspace_id=workspace_id,
        project_id=project_id,
        correlation_id=corr,
        repo_full_name=existing.get("repo_full_name") if isinstance(existing, dict) else None,
        status="revoked" if existing else "noop",
    )
    return existing is not None


def _record_observed_head(workspace_id: str, project_id: str, pr_number: int, head_sha: str) -> int:
    key = (workspace_id, project_id, pr_number)
    current = _head_trackers.get(key)
    cleaned = head_sha.strip()
    if current is None:
        _head_trackers[key] = _HeadTracker(head_sha=cleaned, generation=1)
        return 1
    if current.head_sha.lower() != cleaned.lower():
        next_gen = current.generation + 1
        _head_trackers[key] = _HeadTracker(head_sha=cleaned, generation=next_gen)
        _purge_project_cache(workspace_id, project_id)
        return next_gen
    return current.generation


def _known_head_sha(workspace_id: str, project_id: str, pr_number: int) -> str | None:
    tracker = _head_trackers.get((workspace_id, project_id, pr_number))
    return tracker.head_sha if tracker is not None else None


def _select_pr(linked_prs: list[GitHubLinkedPR], requested_pr: int | None) -> GitHubLinkedPR | None:
    if requested_pr is not None:
        for pr in linked_prs:
            if pr.number == requested_pr:
                return pr
        return None
    if not linked_prs:
        return None
    return linked_prs[0]


def _filter_checks(checks: GitHubChecksSummary, *, only_failing: bool) -> dict[str, Any]:
    dumped = checks.model_dump(mode="json")
    if only_failing:
        dumped["checks"] = [
            c
            for c in dumped["checks"]
            if c.get("conclusion") in {"failure", "timed_out", "action_required"}
        ]
    return dumped


def _make_error_projection(
    *,
    workspace_id: str,
    project_id: str,
    kind: GitHubErrorKind,
    reason: str,
    correlation_id: str,
    audit_ref: str,
    binding: ProjectGitHubBinding | None,
    retry_after_seconds: int | None = None,
    rate_limit_reset_at: str | None = None,
) -> WorksurfaceProjection:
    return WorksurfaceProjection(
        workspace_id=workspace_id,
        project_id=project_id,
        status=kind,
        error_kind=kind,
        reason=reason,
        retry_after_seconds=retry_after_seconds,
        rate_limit_reset_at=rate_limit_reset_at,
        stale=False,
        observed_at=datetime.now(UTC).isoformat(),
        correlation_id=correlation_id,
        audit_ref=audit_ref,
        binding=binding,
    )


def _cached_fallback(
    cache_key: tuple[str, str, str, str, str],
    *,
    project_gen: int,
    exc: GitHubWorksurfaceReadError,
    correlation_id: str,
    audit_ref: str,
) -> WorksurfaceProjection | None:
    if exc.kind not in {"rate_limited", "timeout", "network_error"}:
        return None
    entry = _scoped_cache.get(cache_key)
    if entry is None or entry.head_generation != project_gen:
        return None
    stale_copy = copy.deepcopy(entry.payload)
    return stale_copy.model_copy(
        update={
            "stale": True,
            "error_kind": exc.kind,
            "reason": f"Showing stale cached data ({exc.message})",
            "retry_after_seconds": exc.retry_after_seconds,
            "rate_limit_reset_at": exc.rate_limit_reset_at,
            "correlation_id": correlation_id,
            "audit_ref": audit_ref,
        }
    )


def _validate_post_io_projection(
    *,
    user_id: str,
    workspace_id: str,
    project_id: str,
    binding: ProjectGitHubBinding,
    projection: WorksurfaceProjection,
    correlation_id: str,
) -> WorksurfaceProjection | None:
    """Reject superseded or unbound projections before caching/returning them."""
    current_binding = get_project_binding(workspace_id, project_id)
    if current_binding is None:
        audit_ref = _audit(
            "github_worksurface.read",
            user_id,
            workspace_id=workspace_id,
            project_id=project_id,
            correlation_id=correlation_id,
            repo_full_name=binding.repo_full_name,
            status="unbound_source",
        )
        return _make_error_projection(
            workspace_id=workspace_id,
            project_id=project_id,
            kind="unbound_source",
            reason="GitHub repository binding was removed while reading this Project.",
            correlation_id=correlation_id,
            audit_ref=audit_ref,
            binding=None,
        )
    if current_binding.repo_full_name.lower() != binding.repo_full_name.lower():
        audit_ref = _audit(
            "github_worksurface.read",
            user_id,
            workspace_id=workspace_id,
            project_id=project_id,
            correlation_id=correlation_id,
            repo_full_name=current_binding.repo_full_name,
            status="stale_head_quarantined",
        )
        return _make_error_projection(
            workspace_id=workspace_id,
            project_id=project_id,
            kind="stale_head_quarantined",
            reason="Project repository binding changed mid-flight; superseded result quarantined.",
            correlation_id=correlation_id,
            audit_ref=audit_ref,
            binding=current_binding,
        )
    selected_pr_dict = projection.selected_pr
    if isinstance(selected_pr_dict, dict):
        sel_num = selected_pr_dict.get("number")
        sel_sha = selected_pr_dict.get("head_sha")
        if isinstance(sel_num, int) and isinstance(sel_sha, str) and sel_sha:
            tracked_now = _known_head_sha(workspace_id, project_id, sel_num)
            if tracked_now and tracked_now.lower() != sel_sha.lower():
                audit_ref = _audit(
                    "github_worksurface.read",
                    user_id,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    correlation_id=correlation_id,
                    repo_full_name=binding.repo_full_name,
                    status="stale_head_quarantined",
                )
                return _make_error_projection(
                    workspace_id=workspace_id,
                    project_id=project_id,
                    kind="stale_head_quarantined",
                    reason=(
                        f"Quarantined superseded projection for head {sel_sha[:8]}; "
                        f"active head is {tracked_now[:8]}."
                    ),
                    correlation_id=correlation_id,
                    audit_ref=audit_ref,
                    binding=current_binding,
                )
    return None


async def read_worksurface(
    user_id: str,
    workspace_id: str,
    project_id: str,
    *,
    state: Literal["open", "closed", "all"] = "open",
    page: int = 1,
    per_page: int = 20,
    issue_number: int | None = None,
    pr_number: int | None = None,
    expected_head_sha: str | None = None,
    only_failing: bool = False,
    force_refresh: bool = False,
    correlation_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> WorksurfaceProjection:
    """Read the Project's truthful GitHub `issue -> PR -> checks` projection."""
    # Scope check #1: before any read or cache access.
    await project_composition.authorize_composition(user_id, workspace_id, project_id)
    corr = correlation_id or uuid.uuid4().hex
    binding = get_project_binding(workspace_id, project_id)
    if binding is None:
        audit_ref = _audit(
            "github_worksurface.read",
            user_id,
            workspace_id=workspace_id,
            project_id=project_id,
            correlation_id=corr,
            status="unbound_source",
        )
        return _make_error_projection(
            workspace_id=workspace_id,
            project_id=project_id,
            kind="unbound_source",
            reason="No GitHub repository is bound to this Project. Bind an authorized repository first.",
            correlation_id=corr,
            audit_ref=audit_ref,
            binding=None,
        )

    token = _resolve_user_github_token(user_id)
    if not token:
        audit_ref = _audit(
            "github_worksurface.read",
            user_id,
            workspace_id=workspace_id,
            project_id=project_id,
            correlation_id=corr,
            repo_full_name=binding.repo_full_name,
            status="unconfigured",
        )
        return _make_error_projection(
            workspace_id=workspace_id,
            project_id=project_id,
            kind="unconfigured",
            reason="GitHub credential is not configured for your account. Add a read-only GitHub token in Credentials.",
            correlation_id=corr,
            audit_ref=audit_ref,
            binding=binding,
        )

    selector = (
        f"{state}:{page}:{per_page}:{issue_number}:{pr_number}:{expected_head_sha}:{only_failing}"
    )
    cache_key = (workspace_id, project_id, user_id, binding.repo_full_name, selector)
    project_gen = _project_generations.get((workspace_id, project_id), 0)

    if not force_refresh:
        cached = _scoped_cache.get(cache_key)
        if (
            cached is not None
            and cached.head_generation == project_gen
            and time.monotonic() - cached.stored_at < _CACHE_TTL_SECONDS
        ):
            # Re-verify authorization before returning cached state.
            await project_composition.authorize_composition(user_id, workspace_id, project_id)
            audit_ref = _audit(
                "github_worksurface.read",
                user_id,
                workspace_id=workspace_id,
                project_id=project_id,
                correlation_id=corr,
                repo_full_name=binding.repo_full_name,
                status="cached_ok",
            )
            return copy.deepcopy(cached.payload).model_copy(
                update={"correlation_id": corr, "audit_ref": audit_ref}
            )

    try:
        projection = await _fetch_live_projection(
            user_id=user_id,
            workspace_id=workspace_id,
            project_id=project_id,
            binding=binding,
            token=token,
            state=state,
            page=page,
            per_page=per_page,
            issue_number=issue_number,
            pr_number=pr_number,
            expected_head_sha=expected_head_sha,
            only_failing=only_failing,
            correlation_id=corr,
            client=client,
        )
    except GitHubWorksurfaceReadError as exc:
        # Scope check #2 even on error path.
        await project_composition.authorize_composition(user_id, workspace_id, project_id)
        audit_ref = _audit(
            "github_worksurface.read",
            user_id,
            workspace_id=workspace_id,
            project_id=project_id,
            correlation_id=corr,
            repo_full_name=binding.repo_full_name,
            status=exc.kind,
        )
        fallback = _cached_fallback(
            cache_key,
            project_gen=project_gen,
            exc=exc,
            correlation_id=corr,
            audit_ref=audit_ref,
        )
        if fallback is not None:
            return fallback
        return _make_error_projection(
            workspace_id=workspace_id,
            project_id=project_id,
            kind=exc.kind,
            reason=exc.message,
            correlation_id=corr,
            audit_ref=audit_ref,
            binding=binding,
            retry_after_seconds=exc.retry_after_seconds,
            rate_limit_reset_at=exc.rate_limit_reset_at,
        )

    # Scope check #2: re-authorize after upstream I/O before returning/caching data.
    await project_composition.authorize_composition(user_id, workspace_id, project_id)
    rejected = _validate_post_io_projection(
        user_id=user_id,
        workspace_id=workspace_id,
        project_id=project_id,
        binding=binding,
        projection=projection,
        correlation_id=corr,
    )
    if rejected is not None:
        return rejected

    cache_gen = _project_generations.get((workspace_id, project_id), 0)
    _scoped_cache[cache_key] = _ScopedCacheEntry(
        stored_at=time.monotonic(),
        head_generation=cache_gen,
        payload=copy.deepcopy(projection),
    )
    return projection


async def _fetch_live_projection(
    *,
    user_id: str,
    workspace_id: str,
    project_id: str,
    binding: ProjectGitHubBinding,
    token: str,
    state: Literal["open", "closed", "all"],
    page: int,
    per_page: int,
    issue_number: int | None,
    pr_number: int | None,
    expected_head_sha: str | None,
    only_failing: bool,
    correlation_id: str,
    client: httpx.AsyncClient | None,
) -> WorksurfaceProjection:
    api_base = _api_base()
    web_base = _web_base()
    issues, next_cursor = await fetch_issues(
        binding.repo_full_name,
        token=token,
        state=state,
        page=page,
        per_page=per_page,
        api_base=api_base,
        web_base=web_base,
        client=client,
    )
    selected_issue_obj = None
    if issue_number is not None:
        selected_issue_obj = next((i for i in issues if i.number == issue_number), None)
    elif issues:
        selected_issue_obj = issues[0]

    active_issue_num = issue_number or (selected_issue_obj.number if selected_issue_obj else None)
    linked_prs: list[GitHubLinkedPR] = []
    if active_issue_num is not None:
        linked_prs = await fetch_issue_linked_prs(
            binding.repo_full_name,
            active_issue_num,
            token=token,
            api_base=api_base,
            web_base=web_base,
            client=client,
        )

    selected_pr_obj = _select_pr(linked_prs, pr_number)
    if pr_number is not None and selected_pr_obj is None:
        direct_pr = await fetch_pull_request(
            binding.repo_full_name,
            pr_number,
            token=token,
            api_base=api_base,
            web_base=web_base,
            client=client,
        )
        selected_pr_obj = direct_pr
        linked_prs = [direct_pr, *[p for p in linked_prs if p.number != direct_pr.number]]
    checks_payload: dict[str, Any] | None = None
    if selected_pr_obj is not None and selected_pr_obj.head_sha:
        tracked_head = _known_head_sha(workspace_id, project_id, selected_pr_obj.number)
        active_head = expected_head_sha or selected_pr_obj.head_sha
        if tracked_head and tracked_head.lower() != active_head.lower() and expected_head_sha:
            raise GitHubWorksurfaceReadError(
                "stale_head_quarantined",
                f"Quarantined stale head {expected_head_sha[:8]}; active head is {tracked_head[:8]}.",
            )
        _record_observed_head(
            workspace_id, project_id, selected_pr_obj.number, selected_pr_obj.head_sha
        )
        gen_before_checks = _project_generations.get((workspace_id, project_id), 0)
        checks_summary = await fetch_pr_checks(
            binding.repo_full_name,
            selected_pr_obj.head_sha,
            token=token,
            expected_head_sha=expected_head_sha or selected_pr_obj.head_sha,
            api_base=api_base,
            web_base=web_base,
            client=client,
        )
        # Reject superseded checks if a synchronize webhook / rebind arrived while awaiting I/O.
        tracked_after = _known_head_sha(workspace_id, project_id, selected_pr_obj.number)
        gen_after_checks = _project_generations.get((workspace_id, project_id), 0)
        if (
            tracked_after and tracked_after.lower() != selected_pr_obj.head_sha.lower()
        ) or gen_after_checks != gen_before_checks:
            raise GitHubWorksurfaceReadError(
                "stale_head_quarantined",
                f"Quarantined superseded checks for head {selected_pr_obj.head_sha[:8]}; "
                f"active head is {(tracked_after or 'updated')[:8]}.",
            )
        checks_payload = _filter_checks(checks_summary, only_failing=only_failing)

    status: Literal["ok", "empty"] = "ok" if (issues or linked_prs) else "empty"
    audit_ref = _audit(
        "github_worksurface.read",
        user_id,
        workspace_id=workspace_id,
        project_id=project_id,
        correlation_id=correlation_id,
        repo_full_name=binding.repo_full_name,
        status=status,
        extra={
            "issue_number": active_issue_num,
            "pr_number": selected_pr_obj.number if selected_pr_obj else None,
            "head_sha": selected_pr_obj.head_sha if selected_pr_obj else None,
        },
    )
    return WorksurfaceProjection(
        workspace_id=workspace_id,
        project_id=project_id,
        status=status,
        observed_at=datetime.now(UTC).isoformat(),
        correlation_id=correlation_id,
        audit_ref=audit_ref,
        binding=binding,
        issues=[i.model_dump(mode="json") for i in issues],
        selected_issue=selected_issue_obj.model_dump(mode="json") if selected_issue_obj else None,
        linked_prs=[p.model_dump(mode="json") for p in linked_prs],
        selected_pr=selected_pr_obj.model_dump(mode="json") if selected_pr_obj else None,
        checks=checks_payload,
        pagination={"page": page, "per_page": per_page, "next_cursor": next_cursor},
    )


async def project_widget_data(
    user_id: str,
    workspace_id: str,
    project_id: str,
    region: HomeRegion,
    *,
    correlation_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Serve `widget-data/{instance_id}` for GitHub worksurface widget instances."""
    cfg = region.config or {}
    module_id = region.module or "github-issues"
    state_raw = str(cfg.get("state") or "open")
    state: Literal["open", "closed", "all"] = (
        state_raw if state_raw in {"open", "closed", "all"} else "open"  # type: ignore[assignment]
    )
    issue_num = cfg.get("selected_issue") or cfg.get("issue_number")
    pr_num = cfg.get("pr_number")
    only_failing = bool(cfg.get("only_failing", False))
    limit = int(cfg.get("limit") or 10)

    projection = await read_worksurface(
        user_id,
        workspace_id,
        project_id,
        state=state,
        per_page=max(1, min(limit, 50)),
        issue_number=int(issue_num) if isinstance(issue_num, int) else None,
        pr_number=int(pr_num) if isinstance(pr_num, int) else None,
        only_failing=only_failing,
        correlation_id=correlation_id,
        client=client,
    )
    widget_status = "ok" if projection.status in {"ok", "empty"} else "unavailable"
    return {
        "workspace_id": workspace_id,
        "project_id": project_id,
        "instance_id": region.id,
        "module": module_id,
        "resource_type": region.resource_type,
        "resource_id": region.resource_id,
        "status": widget_status,
        "reason": projection.reason,
        "data": projection.model_dump(mode="json"),
    }


def _extract_prompt_int(pattern: re.Pattern[str], prompt: str, explicit: int | None) -> int | None:
    if explicit is not None:
        return explicit
    match = pattern.search(prompt)
    return int(match.group(1)) if match else None


def _infer_requested_module(
    prompt: str,
    *,
    issue_number: int | None,
    pr_number: int | None,
) -> tuple[str, dict[str, Any], str]:
    if _WRITE_INTENT_RE.search(prompt):
        raise WriteIntentRefused(
            "GitHub worksurface access is strictly read-only; write/merge actions cannot piggyback on read grants."
        )
    parsed_issue = _extract_prompt_int(_ISSUE_NUM_RE, prompt, issue_number)
    parsed_pr = _extract_prompt_int(_PR_NUM_RE, prompt, pr_number)

    if _CHECKS_INTENT_RE.search(prompt):
        cfg: dict[str, Any] = {"only_failing": "fail" in prompt.lower()}
        if parsed_pr is not None:
            cfg["pr_number"] = parsed_pr
        return "github-checks", cfg, "Requested failing/active checks for the selected PR head."
    if _PR_INTENT_RE.search(prompt):
        cfg = {"tab": "diff" if "diff" in prompt.lower() else "files", "show_heuristic_links": True}
        if parsed_issue is not None:
            cfg["issue_number"] = parsed_issue
        if parsed_pr is not None:
            cfg["pr_number"] = parsed_pr
        return "github-change-inspector", cfg, "Requested PRs linked to the selected issue."
    cfg = {"state": "open", "limit": 10}
    if parsed_issue is not None:
        cfg["selected_issue"] = parsed_issue
    return "github-issues", cfg, "Requested GitHub issues for the Project's bound repository."


async def resolve_adaptive_request(
    user_id: str,
    workspace_id: str,
    project_id: str,
    prompt: str,
    *,
    issue_number: int | None = None,
    pr_number: int | None = None,
    head_sha: str | None = None,
    correlation_id: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Handle a typed worksurface request without needing write grants on GitHub (AC3).

    Reuses an existing matching adaptive region when repeated; leaves prior
    adaptive and pinned regions visible when a complementary module is requested.
    """
    _project, can_write = await project_composition.authorize_composition(
        user_id, workspace_id, project_id
    )
    corr = correlation_id or uuid.uuid4().hex
    module_id, config, reason = _infer_requested_module(
        prompt, issue_number=issue_number, pr_number=pr_number
    )
    binding = get_project_binding(workspace_id, project_id)
    resource_type = "github_repo" if binding is not None else "none"
    resource_id = binding.repo_full_name if binding is not None else None

    record = project_composition.effective(workspace_id, project_id)
    existing_adaptive = [r for r in record.layout.regions if not r.pinned]
    matching = next((r for r in existing_adaptive if r.module == module_id), None)
    reused = matching is not None

    if can_write:
        scope = home_layouts.CompositionScope(
            host="project", workspace_id=workspace_id, project_id=project_id
        )
        if matching is not None:
            record = home_layouts.configure_region(
                scope,
                matching.id,
                config=config,
                expected_revision=record.revision,
            )
            instance_id = matching.id
        else:
            record = home_layouts.add_region(
                scope,
                module=module_id,
                config=config,
                resource_type=resource_type,
                resource_id=resource_id,
                pinned=False,
                reason=reason,
                expected_revision=record.revision,
            )
            added = next(
                (r for r in reversed(record.layout.regions) if r.module == module_id), None
            )
            instance_id = added.id if added is not None else ""
    else:
        instance_id = matching.id if matching is not None else f"preview-{module_id}"

    projection = await read_worksurface(
        user_id,
        workspace_id,
        project_id,
        issue_number=config.get("issue_number") or config.get("selected_issue") or issue_number,
        pr_number=config.get("pr_number") or pr_number,
        expected_head_sha=head_sha,
        only_failing=bool(config.get("only_failing", False)),
        correlation_id=corr,
        client=client,
    )
    return {
        "ok": True,
        "module": module_id,
        "instance_id": instance_id,
        "reused": reused,
        "composed": can_write,
        "revision": record.revision,
        "regions": [r.model_dump(mode="json") for r in record.layout.regions],
        "correlation_id": corr,
        "audit_ref": projection.audit_ref,
        "projection": projection.model_dump(mode="json"),
    }


def verify_webhook_signature(payload_bytes: bytes, signature: str | None, secret: str) -> bool:
    """Verify GitHub HMAC-SHA256 webhook signature."""
    if not signature or not signature.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(f"sha256={expected}", signature)


def _record_delivery(delivery_id: str | None) -> bool:
    if not delivery_id or not delivery_id.strip():
        return True
    cleaned = delivery_id.strip()[:128]
    if cleaned in _seen_deliveries:
        return False
    _seen_deliveries.add(cleaned)
    _seen_delivery_order.append(cleaned)
    while len(_seen_delivery_order) > _MAX_SEEN_DELIVERIES:
        evicted = _seen_delivery_order.popleft()
        _seen_deliveries.discard(evicted)
    return True


def invalidate_from_webhook(
    *,
    delivery_id: str | None,
    event: str,
    payload: dict[str, Any],
    scope_workspace_id: str | None = None,
    scope_project_id: str | None = None,
) -> dict[str, Any]:
    """Deduplicate webhook delivery ID and invalidate only authorized matching bindings."""
    if not _record_delivery(delivery_id):
        return {"status": "duplicate_delivery", "invalidated_projects": []}

    repo_obj = payload.get("repository") if isinstance(payload.get("repository"), dict) else {}
    repo_full = str(repo_obj.get("full_name") or "").strip().lower()
    repo_id = repo_obj.get("id") if isinstance(repo_obj.get("id"), int) else None
    if not repo_full and repo_id is None:
        return {"status": "ignored", "invalidated_projects": []}

    pr_obj = payload.get("pull_request") if isinstance(payload.get("pull_request"), dict) else None
    pr_number = pr_obj.get("number") if isinstance(pr_obj, dict) else None
    new_head_sha = (
        str((pr_obj.get("head") or {}).get("sha") or "").strip()
        if isinstance(pr_obj, dict) and isinstance(pr_obj.get("head"), dict)
        else ""
    )

    invalidated: list[str] = []
    for key, raw in list(binding_store.items()):
        if not isinstance(raw, dict):
            continue
        b_ws = str(raw.get("workspace_id") or "")
        b_proj = str(raw.get("project_id") or "")
        if scope_workspace_id and b_ws != scope_workspace_id:
            continue
        if scope_project_id and b_proj != scope_project_id:
            continue
        matches_name = repo_full and str(raw.get("repo_full_name") or "").lower() == repo_full
        matches_id = repo_id is not None and raw.get("repo_id") == repo_id
        if not (matches_name or matches_id):
            continue
        _purge_project_cache(b_ws, b_proj)
        if isinstance(pr_number, int) and pr_number > 0 and new_head_sha:
            _record_observed_head(b_ws, b_proj, pr_number, new_head_sha)
        invalidated.append(key)

    return {
        "status": "invalidated" if invalidated else "no_matching_binding",
        "event": event,
        "invalidated_projects": invalidated,
        "head_sha": new_head_sha or None,
    }


def reset_for_tests() -> None:
    """Clear durable bindings and in-memory caches between tests."""
    for key in list(binding_store.keys()):
        binding_store.pop(key, None)
    _scoped_cache.clear()
    _head_trackers.clear()
    _project_generations.clear()
    _seen_deliveries.clear()
    _seen_delivery_order.clear()
