"""Governed read-only GitHub worksurface boundary (#2808).

Provides narrowly typed, read-only GitHub REST API projections for the
`issue -> PR -> checks` worksurface. Deliberately holds zero write operations
(no PR creation, no merge, no comment, no webhook installation) and never runs
arbitrary `gh` shell commands.

Truthfulness invariants enforced here:
- Repository identity is validated strictly as `owner/name`; user-provided URLs
  are never fetched directly.
- Explicit PR links (timeline cross-references and closing keywords) and
  heuristic `#N` mentions are labeled separately (`explicit` vs `heuristic`).
- Merged PRs are never inferred as "issue resolved"; `state` and `merged` are
  reported distinctly.
- Zero check runs report `overall_state="no_checks"`, never `"passing"`.
- Untrusted provider text (titles, bodies, patches, check output) is redacted
  for secret patterns, stripped of control characters, and truncated.
- External links are validated against the trusted GitHub web origin so no
  `javascript:` or foreign-origin URL reaches a widget payload.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import parse_qs, urlsplit

import httpx
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from maistro.http import shared_client
from maistro.security.redact import redact

DEFAULT_GITHUB_API_BASE = "https://api.github.com"
DEFAULT_GITHUB_WEB_BASE = "https://github.com"
GITHUB_API_VERSION = "2022-11-28"

_REPO_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_LINK_NEXT_RE = re.compile(r'<([^>]+)>;\s*rel="next"')
_CLOSING_KEYWORD_RE = re.compile(
    r"\b(?P<kw>close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(?P<num>[0-9]+)\b",
    re.IGNORECASE,
)
_HEURISTIC_MENTION_RE = re.compile(r"(?<![A-Za-z0-9_])#(?P<num>[0-9]+)\b")

_MAX_TITLE_LEN = 300
_MAX_BODY_EXCERPT = 1200
_MAX_PATCH_EXCERPT = 4000
_MAX_FILES_PER_PR = 25
_MAX_LINKED_PRS = 10
_CHECK_RUNS_PER_PAGE = 100
_MAX_CHECK_RUN_PAGES = 20

GitHubErrorKind = Literal[
    "unconfigured",
    "unbound_source",
    "disconnected_credential",
    "restricted_object",
    "rate_limited",
    "timeout",
    "network_error",
    "stale_head_quarantined",
]

# External GitHub REST check-run vocabulary (not a Maistro execution lifecycle);
# validated against `_KNOWN_CHECK_STATUSES` and `_KNOWN_OVERALL_STATES` on the models.
CheckStatus = str
CheckConclusion = Literal[
    "success",
    "failure",
    "neutral",
    "cancelled",
    "skipped",
    "timed_out",
    "action_required",
    "stale",
]
ChecksOverallState = str

_KNOWN_CHECK_STATUSES: frozenset[str] = frozenset(
    {"queued", "in_progress", "completed", "pending", "unknown"}
)
_KNOWN_OVERALL_STATES: frozenset[str] = frozenset(
    {"passing", "failing", "pending", "no_checks", "cancelled", "skipped", "degraded"}
)


def _validate_check_status(value: str) -> str:
    if value not in _KNOWN_CHECK_STATUSES:
        raise ValueError(f"unsupported check status: {value!r}")
    return value


def _validate_checks_overall_state(value: str) -> str:
    if value not in _KNOWN_OVERALL_STATES:
        raise ValueError(f"unsupported checks overall state: {value!r}")
    return value


_KNOWN_CHECK_CONCLUSIONS: frozenset[str] = frozenset(
    {
        "success",
        "failure",
        "neutral",
        "cancelled",
        "skipped",
        "timed_out",
        "action_required",
        "stale",
    }
)
_FAILING_CONCLUSIONS: frozenset[str] = frozenset({"failure", "timed_out", "action_required"})


class GitHubWorksurfaceReadError(RuntimeError):
    """Typed upstream failure from the governed GitHub read boundary."""

    def __init__(
        self,
        kind: GitHubErrorKind,
        message: str,
        *,
        status_code: int | None = None,
        retry_after_seconds: int | None = None,
        rate_limit_reset_at: str | None = None,
    ) -> None:
        super().__init__(message)
        self.kind: GitHubErrorKind = kind
        self.message = message
        self.status_code = status_code
        self.retry_after_seconds = retry_after_seconds
        self.rate_limit_reset_at = rate_limit_reset_at


class GitHubRepoIdentity(BaseModel):
    """Immutable repository identity projected from GitHub."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repo_id: int | None = None
    owner: str
    name: str
    full_name: str
    web_url: str
    default_branch: str | None = None


class GitHubIssueSummary(BaseModel):
    """Minimal read-only issue projection."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    number: int
    node_id: str = ""
    title: str
    state: str
    author: str = ""
    labels: tuple[str, ...] = ()
    web_url: str | None = None
    updated_at: str | None = None
    body_excerpt: str = ""


class GitHubChangedFile(BaseModel):
    """Bounded changed-file projection for the change inspector."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: str
    status: str = "modified"
    additions: int = 0
    deletions: int = 0
    patch_excerpt: str = ""


class GitHubLinkedPR(BaseModel):
    """PR linked to an issue, with explicit vs heuristic linkage provenance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    number: int
    node_id: str = ""
    title: str
    state: str
    draft: bool = False
    merged: bool = False
    base_ref: str = ""
    base_sha: str = ""
    head_ref: str = ""
    head_sha: str = ""
    head_repo_full_name: str | None = None
    is_fork: bool = False
    linkage_kind: Literal["explicit", "heuristic"]
    linkage_evidence: str
    changed_files_count: int = 0
    additions: int = 0
    deletions: int = 0
    changed_files: tuple[GitHubChangedFile, ...] = ()
    web_url: str | None = None
    updated_at: str | None = None


class GitHubCheckRun(BaseModel):
    """Single check run bound to a specific head SHA."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    check_run_id: int
    name: str
    status: Annotated[CheckStatus, AfterValidator(_validate_check_status)]
    conclusion: CheckConclusion | None = None
    head_sha: str
    check_app: str | None = None
    web_url: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


class GitHubChecksSummary(BaseModel):
    """Truthful check-run summary for one head SHA."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    head_sha: str
    overall_state: Annotated[ChecksOverallState, AfterValidator(_validate_checks_overall_state)]
    total_count: int
    passed_count: int
    failed_count: int
    pending_count: int
    skipped_count: int
    cancelled_count: int
    observed_at: str
    checks: tuple[GitHubCheckRun, ...] = Field(default_factory=tuple)


def parse_repo_full_name(repo: str) -> tuple[str, str]:
    """Validate and split `owner/name`, refusing URLs or traversal segments."""
    cleaned = repo.strip()
    if "/" not in cleaned or cleaned.count("/") != 1:
        raise ValueError("repository must be in 'owner/name' form")
    owner, name = cleaned.split("/", 1)
    if (
        owner in {".", ".."}
        or name in {".", ".."}
        or not _REPO_SEGMENT_RE.fullmatch(owner)
        or not _REPO_SEGMENT_RE.fullmatch(name)
    ):
        raise ValueError("repository must be in 'owner/name' form")
    return owner, name


def sanitize_untrusted_text(value: object, *, max_len: int) -> str:
    """Treat GitHub text as untrusted data: strip control chars, redact secrets, bound length."""
    if value is None:
        return ""
    text = _CONTROL_CHARS_RE.sub("", str(value)).strip()
    if not text:
        return ""
    redacted = redact(text)
    return redacted[:max_len]


def trusted_github_web_url(
    raw_url: object, *, web_base: str = DEFAULT_GITHUB_WEB_BASE
) -> str | None:
    """Return `raw_url` only when it is an https URL on the trusted GitHub web host."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        return None
    candidate = raw_url.strip()
    parsed = urlsplit(candidate)
    allowed = urlsplit(web_base.rstrip("/"))
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.hostname.lower() != (allowed.hostname or "").lower()
    ):
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return candidate


def _auth_headers(token: str | None) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": GITHUB_API_VERSION,
        "User-Agent": "maistro-worksurface/1.0",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _parse_rate_limit(headers: Mapping[str, str]) -> tuple[int | None, str | None]:
    retry_after: int | None = None
    reset_at: str | None = None
    raw_retry = headers.get("retry-after") or headers.get("Retry-After")
    if raw_retry and raw_retry.isdigit():
        retry_after = int(raw_retry)
    raw_reset = headers.get("x-ratelimit-reset") or headers.get("X-RateLimit-Reset")
    if raw_reset and raw_reset.isdigit():
        reset_ts = int(raw_reset)
        reset_dt = datetime.fromtimestamp(reset_ts, tz=UTC)
        reset_at = reset_dt.isoformat()
        if retry_after is None:
            retry_after = max(0, int((reset_dt - datetime.now(UTC)).total_seconds()))
    return retry_after, reset_at


def _classify_http_error(response: httpx.Response) -> GitHubWorksurfaceReadError:
    status = response.status_code
    retry_after, reset_at = _parse_rate_limit(response.headers)
    remaining = response.headers.get("x-ratelimit-remaining") or response.headers.get(
        "X-RateLimit-Remaining"
    )
    if status == 401:
        return GitHubWorksurfaceReadError(
            "disconnected_credential",
            "GitHub rejected the configured credential (HTTP 401). Reconnect your token in Credentials.",
            status_code=status,
        )
    if status == 429 or (status == 403 and remaining == "0"):
        return GitHubWorksurfaceReadError(
            "rate_limited",
            "GitHub API rate limit reached. Wait until the reset window before refreshing.",
            status_code=status,
            retry_after_seconds=retry_after,
            rate_limit_reset_at=reset_at,
        )
    if status in (403, 404):
        return GitHubWorksurfaceReadError(
            "restricted_object",
            f"GitHub object is missing or not accessible with the current token (HTTP {status}).",
            status_code=status,
        )
    return GitHubWorksurfaceReadError(
        "network_error",
        f"GitHub returned an upstream error (HTTP {status}).",
        status_code=status,
    )


async def _github_get_json(
    path: str,
    *,
    token: str | None,
    params: dict[str, Any] | None = None,
    api_base: str = DEFAULT_GITHUB_API_BASE,
    client: httpx.AsyncClient | None = None,
    timeout: float = 15.0,
) -> tuple[Any, Mapping[str, str]]:
    url = f"{api_base.rstrip('/')}/{path.lstrip('/')}"
    headers = _auth_headers(token)
    try:
        if client is not None:
            response = await client.get(url, params=params, headers=headers, timeout=timeout)
        else:
            async with shared_client(timeout=timeout) as pooled:
                response = await pooled.get(url, params=params, headers=headers)
    except httpx.TimeoutException as exc:
        raise GitHubWorksurfaceReadError(
            "timeout", "GitHub read timed out before responding."
        ) from exc
    except httpx.HTTPError as exc:
        raise GitHubWorksurfaceReadError(
            "network_error", f"Could not reach GitHub ({type(exc).__name__})."
        ) from exc
    if response.status_code >= 400:
        raise _classify_http_error(response)
    try:
        return response.json(), response.headers
    except ValueError as exc:
        raise GitHubWorksurfaceReadError(
            "network_error", "GitHub returned an unreadable response payload."
        ) from exc


def _extract_next_page_cursor(headers: Mapping[str, str]) -> str | None:
    link = headers.get("link") or headers.get("Link") or ""
    match = _LINK_NEXT_RE.search(link)
    if not match:
        return None
    query = parse_qs(urlsplit(match.group(1)).query)
    page_values = query.get("page")
    return page_values[0] if page_values else None


def _closing_keyword_evidence(text: str, issue_number: int) -> str | None:
    target = str(int(issue_number))
    for match in _CLOSING_KEYWORD_RE.finditer(text):
        if match.group("num") == target:
            return f"closing_keyword:{match.group('kw')} #{target}"
    return None


def _heuristic_mention_evidence(text: str, issue_number: int) -> str | None:
    target = str(int(issue_number))
    for match in _HEURISTIC_MENTION_RE.finditer(text):
        if match.group("num") == target:
            return f"mention:#{target}"
    return None


def _extract_issue_labels(raw_labels: Any) -> tuple[str, ...]:
    if not isinstance(raw_labels, list):
        return ()
    out: list[str] = []
    for item in raw_labels:
        raw_name = item.get("name", "") if isinstance(item, dict) else item
        cleaned = sanitize_untrusted_text(raw_name, max_len=64)
        if cleaned:
            out.append(cleaned)
    return tuple(out)


def _extract_author_login(raw_user: Any) -> str:
    if not isinstance(raw_user, dict):
        return ""
    return sanitize_untrusted_text(raw_user.get("login", ""), max_len=64)


def _project_issue_item(raw: dict[str, Any], *, web_base: str) -> GitHubIssueSummary | None:
    if "pull_request" in raw:
        return None
    number = raw.get("number")
    if not isinstance(number, int) or number <= 0:
        return None
    state = sanitize_untrusted_text(raw.get("state", "open"), max_len=32).lower()
    return GitHubIssueSummary(
        number=number,
        node_id=sanitize_untrusted_text(raw.get("node_id", ""), max_len=128),
        title=sanitize_untrusted_text(raw.get("title", ""), max_len=_MAX_TITLE_LEN),
        state=state or "open",
        author=_extract_author_login(raw.get("user")),
        labels=_extract_issue_labels(raw.get("labels")),
        web_url=trusted_github_web_url(raw.get("html_url"), web_base=web_base),
        updated_at=sanitize_untrusted_text(raw.get("updated_at"), max_len=64) or None,
        body_excerpt=sanitize_untrusted_text(raw.get("body", ""), max_len=_MAX_BODY_EXCERPT),
    )


def _project_changed_files(raw_files: Any) -> tuple[GitHubChangedFile, ...]:
    if not isinstance(raw_files, list):
        return ()
    projected: list[GitHubChangedFile] = []
    for item in raw_files[:_MAX_FILES_PER_PR]:
        if not isinstance(item, dict):
            continue
        projected.append(
            GitHubChangedFile(
                path=sanitize_untrusted_text(item.get("filename", ""), max_len=300),
                status=sanitize_untrusted_text(item.get("status", "modified"), max_len=32)
                or "modified",
                additions=int(item.get("additions") or 0),
                deletions=int(item.get("deletions") or 0),
                patch_excerpt=sanitize_untrusted_text(
                    item.get("patch", ""), max_len=_MAX_PATCH_EXCERPT
                ),
            )
        )
    return tuple(projected)


def _dict_or_empty(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _extract_pr_refs(
    raw: dict[str, Any], repo_full_name: str
) -> tuple[str, str, str, str, str | None, bool]:
    base = _dict_or_empty(raw.get("base"))
    head = _dict_or_empty(raw.get("head"))
    head_repo = _dict_or_empty(head.get("repo"))
    head_repo_full = sanitize_untrusted_text(head_repo.get("full_name"), max_len=200) or None
    is_fork = bool(head_repo_full and head_repo_full.lower() != repo_full_name.lower())
    return (
        sanitize_untrusted_text(base.get("ref", ""), max_len=128),
        sanitize_untrusted_text(base.get("sha", ""), max_len=64),
        sanitize_untrusted_text(head.get("ref", ""), max_len=128),
        sanitize_untrusted_text(head.get("sha", ""), max_len=64),
        head_repo_full,
        is_fork,
    )


def _project_pr_item(
    raw: dict[str, Any],
    *,
    repo_full_name: str,
    linkage_kind: Literal["explicit", "heuristic"],
    linkage_evidence: str,
    changed_files: tuple[GitHubChangedFile, ...],
    web_base: str,
) -> GitHubLinkedPR:
    base_ref, base_sha, head_ref, head_sha, head_repo_full, is_fork = _extract_pr_refs(
        raw, repo_full_name
    )
    state = sanitize_untrusted_text(raw.get("state", "open"), max_len=32).lower()
    return GitHubLinkedPR(
        number=int(raw.get("number") or 0),
        node_id=sanitize_untrusted_text(raw.get("node_id", ""), max_len=128),
        title=sanitize_untrusted_text(raw.get("title", ""), max_len=_MAX_TITLE_LEN),
        state=state or "open",
        draft=bool(raw.get("draft", False)),
        merged=bool(raw.get("merged") or raw.get("merged_at")),
        base_ref=base_ref,
        base_sha=base_sha,
        head_ref=head_ref,
        head_sha=head_sha,
        head_repo_full_name=head_repo_full,
        is_fork=is_fork,
        linkage_kind=linkage_kind,
        linkage_evidence=linkage_evidence,
        changed_files_count=int(raw.get("changed_files") or len(changed_files)),
        additions=int(raw.get("additions") or sum(f.additions for f in changed_files)),
        deletions=int(raw.get("deletions") or sum(f.deletions for f in changed_files)),
        changed_files=changed_files,
        web_url=trusted_github_web_url(raw.get("html_url"), web_base=web_base),
        updated_at=sanitize_untrusted_text(raw.get("updated_at"), max_len=64) or None,
    )


def _is_pending_run(run: GitHubCheckRun) -> bool:
    return run.status in {"queued", "in_progress", "pending"} or run.conclusion is None


def _terminal_checks_state(
    total: int, *, passed: int, cancelled: int, skipped: int
) -> ChecksOverallState:
    if cancelled > 0:
        return "cancelled"
    if passed == 0 and skipped > 0:
        return "skipped"
    if passed > 0 and passed + skipped == total:
        return "passing"
    return "degraded"


def _overall_checks_state(
    total: int,
    *,
    passed: int,
    failed: int,
    pending: int,
    cancelled: int,
    skipped: int,
    incomplete: bool = False,
) -> ChecksOverallState:
    if total == 0:
        return "degraded" if incomplete else "no_checks"
    if failed > 0:
        return "failing"
    if pending > 0:
        return "pending"
    if incomplete:
        return "degraded"
    return _terminal_checks_state(total, passed=passed, cancelled=cancelled, skipped=skipped)


def _count_check_outcomes(runs: list[GitHubCheckRun]) -> tuple[int, int, int, int, int]:
    passed = failed = cancelled = skipped = pending = 0
    for r in runs:
        if r.conclusion == "success":
            passed += 1
        elif r.conclusion in _FAILING_CONCLUSIONS:
            failed += 1
        elif r.conclusion == "cancelled":
            cancelled += 1
        elif r.conclusion in {"skipped", "neutral"}:
            skipped += 1
        if _is_pending_run(r):
            pending += 1
    return passed, failed, cancelled, skipped, pending


def summarize_checks(
    head_sha: str,
    runs: list[GitHubCheckRun],
    *,
    observed_at: str | None = None,
    incomplete: bool = False,
) -> GitHubChecksSummary:
    """Compute a truthful check-run summary. Zero runs is `no_checks`, never `passing`."""
    timestamp = observed_at or datetime.now(UTC).isoformat()
    passed, failed, cancelled, skipped, pending = _count_check_outcomes(runs)
    overall = _overall_checks_state(
        len(runs),
        passed=passed,
        failed=failed,
        pending=pending,
        cancelled=cancelled,
        skipped=skipped,
        incomplete=incomplete,
    )
    return GitHubChecksSummary(
        head_sha=head_sha,
        overall_state=overall,
        total_count=len(runs),
        passed_count=passed,
        failed_count=failed,
        pending_count=pending,
        skipped_count=skipped,
        cancelled_count=cancelled,
        observed_at=timestamp,
        checks=tuple(runs),
    )


async def fetch_repository(
    repo: str,
    *,
    token: str | None,
    api_base: str = DEFAULT_GITHUB_API_BASE,
    web_base: str = DEFAULT_GITHUB_WEB_BASE,
    client: httpx.AsyncClient | None = None,
) -> GitHubRepoIdentity:
    """Read immutable repository identity from GitHub."""
    owner, name = parse_repo_full_name(repo)
    raw, _ = await _github_get_json(
        f"/repos/{owner}/{name}",
        token=token,
        api_base=api_base,
        client=client,
    )
    if not isinstance(raw, dict):
        raise GitHubWorksurfaceReadError("network_error", "Unexpected repository payload shape.")
    canonical_full = sanitize_untrusted_text(raw.get("full_name"), max_len=201) or f"{owner}/{name}"
    c_owner, c_name = parse_repo_full_name(canonical_full)
    repo_id = raw.get("id")
    web_url = (
        trusted_github_web_url(raw.get("html_url"), web_base=web_base)
        or f"{web_base.rstrip('/')}/{c_owner}/{c_name}"
    )
    return GitHubRepoIdentity(
        repo_id=repo_id if isinstance(repo_id, int) else None,
        owner=c_owner,
        name=c_name,
        full_name=f"{c_owner}/{c_name}",
        web_url=web_url,
        default_branch=sanitize_untrusted_text(raw.get("default_branch"), max_len=128) or None,
    )


async def fetch_issues(
    repo: str,
    *,
    token: str | None,
    state: Literal["open", "closed", "all"] = "open",
    page: int = 1,
    per_page: int = 20,
    api_base: str = DEFAULT_GITHUB_API_BASE,
    web_base: str = DEFAULT_GITHUB_WEB_BASE,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[GitHubIssueSummary], str | None]:
    """Read paginated repository issues (PRs filtered out), returning `(issues, next_cursor)`."""
    owner, name = parse_repo_full_name(repo)
    bounded_page = max(1, page)
    bounded_per_page = max(1, min(per_page, 50))
    raw, headers = await _github_get_json(
        f"/repos/{owner}/{name}/issues",
        token=token,
        params={"state": state, "page": bounded_page, "per_page": bounded_per_page},
        api_base=api_base,
        client=client,
    )
    if not isinstance(raw, list):
        raise GitHubWorksurfaceReadError("network_error", "Unexpected issues payload shape.")
    issues: list[GitHubIssueSummary] = []
    for item in raw:
        if isinstance(item, dict):
            projected = _project_issue_item(item, web_base=web_base)
            if projected is not None:
                issues.append(projected)
    return issues, _extract_next_page_cursor(headers)


def _repo_from_api_url(raw_url: Any) -> str | None:
    if not isinstance(raw_url, str) or not raw_url:
        return None
    parts = [p for p in urlsplit(raw_url).path.split("/") if p]
    if len(parts) >= 3 and parts[0] == "repos":
        return f"{parts[1]}/{parts[2]}"
    return None


def _repo_from_html_url(raw_url: Any) -> str | None:
    if not isinstance(raw_url, str) or not raw_url:
        return None
    parts = [p for p in urlsplit(raw_url).path.split("/") if p]
    if len(parts) >= 4 and parts[2] in {"pull", "issues"}:
        return f"{parts[0]}/{parts[1]}"
    return None


def _extract_timeline_source_repo(issue_obj: dict[str, Any]) -> str | None:
    """Extract `owner/name` repository identity from a timeline cross-reference source issue."""
    repo_obj = issue_obj.get("repository")
    full_name = repo_obj.get("full_name") if isinstance(repo_obj, dict) else None
    if isinstance(full_name, str) and "/" in full_name.strip():
        return full_name.strip()
    return (
        _repo_from_api_url(issue_obj.get("repository_url"))
        or _repo_from_api_url(issue_obj.get("url"))
        or _repo_from_html_url(issue_obj.get("html_url"))
    )


def _timeline_source_matches_repo(issue_obj: dict[str, Any], expected_repo: str | None) -> bool:
    if expected_repo is None:
        return True
    source_repo = _extract_timeline_source_repo(issue_obj)
    return source_repo is None or source_repo.lower() == expected_repo.strip().lower()


def _timeline_event_pr_link(
    event: Any, *, expected_repo: str | None = None
) -> tuple[int, str] | None:
    if not isinstance(event, dict):
        return None
    ev_type = str(event.get("event") or "")
    if ev_type not in {"cross-referenced", "connected"}:
        return None
    issue_obj = _dict_or_empty(event.get("source")).get("issue")
    if not isinstance(issue_obj, dict) or "pull_request" not in issue_obj:
        return None
    if not _timeline_source_matches_repo(issue_obj, expected_repo):
        return None
    pr_num = issue_obj.get("number")
    return (pr_num, f"timeline:{ev_type}") if isinstance(pr_num, int) and pr_num > 0 else None


def _timeline_linked_pr_numbers(events: Any, *, expected_repo: str | None = None) -> dict[int, str]:
    linked: dict[int, str] = {}
    if not isinstance(events, list):
        return linked
    for event in events:
        found = _timeline_event_pr_link(event, expected_repo=expected_repo)
        if found is not None:
            linked.setdefault(found[0], found[1])
    return linked


def _collect_pr_links(
    pulls_raw: Any,
    issue_number: int,
    explicit_evidence: dict[int, str],
) -> tuple[dict[int, dict[str, Any]], dict[int, str]]:
    pr_by_number: dict[int, dict[str, Any]] = {}
    heuristic_evidence: dict[int, str] = {}
    if not isinstance(pulls_raw, list):
        return pr_by_number, heuristic_evidence
    for pr in pulls_raw:
        if not isinstance(pr, dict) or not isinstance(pr.get("number"), int):
            continue
        num = int(pr["number"])
        pr_by_number[num] = pr
        combined = f"{pr.get('title') or ''}\n{pr.get('body') or ''}"
        closing = _closing_keyword_evidence(combined, issue_number)
        if closing:
            explicit_evidence.setdefault(num, closing)
        elif num not in explicit_evidence:
            mention = _heuristic_mention_evidence(combined, issue_number)
            if mention:
                heuristic_evidence.setdefault(num, mention)
    return pr_by_number, heuristic_evidence


async def _hydrate_linked_pr(
    owner: str,
    name: str,
    pr_num: int,
    cached_raw: dict[str, Any] | None,
    *,
    linkage_kind: Literal["explicit", "heuristic"],
    linkage_evidence: str,
    token: str | None,
    api_base: str,
    web_base: str,
    client: httpx.AsyncClient | None,
) -> GitHubLinkedPR | None:
    raw_pr = cached_raw
    if raw_pr is None or "changed_files" not in raw_pr:
        fetched_pr, _ = await _github_get_json(
            f"/repos/{owner}/{name}/pulls/{pr_num}",
            token=token,
            api_base=api_base,
            client=client,
        )
        if isinstance(fetched_pr, dict):
            raw_pr = fetched_pr
    if not isinstance(raw_pr, dict):
        return None
    files_raw, _ = await _github_get_json(
        f"/repos/{owner}/{name}/pulls/{pr_num}/files",
        token=token,
        params={"per_page": _MAX_FILES_PER_PR},
        api_base=api_base,
        client=client,
    )
    return _project_pr_item(
        raw_pr,
        repo_full_name=f"{owner}/{name}",
        linkage_kind=linkage_kind,
        linkage_evidence=linkage_evidence,
        changed_files=_project_changed_files(files_raw),
        web_base=web_base,
    )


async def _fetch_timeline_links(
    owner: str,
    name: str,
    issue_number: int,
    *,
    token: str | None,
    api_base: str,
    client: httpx.AsyncClient | None,
) -> dict[int, str]:
    try:
        timeline_raw, _ = await _github_get_json(
            f"/repos/{owner}/{name}/issues/{issue_number}/timeline",
            token=token,
            params={"per_page": 50},
            api_base=api_base,
            client=client,
        )
        return _timeline_linked_pr_numbers(timeline_raw, expected_repo=f"{owner}/{name}")
    except GitHubWorksurfaceReadError as exc:
        if exc.kind in {"disconnected_credential", "rate_limited", "timeout"}:
            raise
        return {}


async def fetch_issue_linked_prs(
    repo: str,
    issue_number: int,
    *,
    token: str | None,
    api_base: str = DEFAULT_GITHUB_API_BASE,
    web_base: str = DEFAULT_GITHUB_WEB_BASE,
    client: httpx.AsyncClient | None = None,
) -> list[GitHubLinkedPR]:
    """Discover PRs linked to `issue_number`, separating explicit links from heuristic mentions."""
    owner, name = parse_repo_full_name(repo)
    if issue_number <= 0:
        raise ValueError("issue_number must be positive")

    explicit_evidence = await _fetch_timeline_links(
        owner, name, issue_number, token=token, api_base=api_base, client=client
    )
    pulls_raw, _ = await _github_get_json(
        f"/repos/{owner}/{name}/pulls",
        token=token,
        params={"state": "all", "per_page": 30, "sort": "updated", "direction": "desc"},
        api_base=api_base,
        client=client,
    )
    pr_by_number, heuristic_evidence = _collect_pr_links(pulls_raw, issue_number, explicit_evidence)
    ordered_numbers = [
        *sorted(explicit_evidence.keys()),
        *[n for n in sorted(heuristic_evidence.keys()) if n not in explicit_evidence],
    ][:_MAX_LINKED_PRS]

    results: list[GitHubLinkedPR] = []
    for pr_num in ordered_numbers:
        is_explicit = pr_num in explicit_evidence
        hydrated = await _hydrate_linked_pr(
            owner,
            name,
            pr_num,
            pr_by_number.get(pr_num),
            linkage_kind="explicit" if is_explicit else "heuristic",
            linkage_evidence=explicit_evidence.get(pr_num) or heuristic_evidence.get(pr_num, ""),
            token=token,
            api_base=api_base,
            web_base=web_base,
            client=client,
        )
        if hydrated is not None:
            results.append(hydrated)
    return results


def _normalize_check_status(raw_status: Any) -> CheckStatus:
    text = str(raw_status or "unknown").lower()
    if text in _KNOWN_CHECK_STATUSES:
        return text
    return "unknown"


def _normalize_check_conclusion(raw_conclusion: Any) -> CheckConclusion | None:
    if raw_conclusion is None:
        return None
    text = str(raw_conclusion).lower()
    if text in _KNOWN_CHECK_CONCLUSIONS:
        return text  # type: ignore[return-value]
    return None


def _extract_check_app(raw_app: Any) -> str | None:
    if not isinstance(raw_app, dict) or not raw_app.get("name"):
        return None
    return sanitize_untrusted_text(raw_app.get("name"), max_len=80) or None


def _project_check_run(
    item: dict[str, Any],
    *,
    fallback_sha: str,
    expected_head_sha: str | None,
    web_base: str,
) -> GitHubCheckRun:
    item_sha = sanitize_untrusted_text(item.get("head_sha") or fallback_sha, max_len=64)
    if expected_head_sha and item_sha.lower() != expected_head_sha.strip().lower():
        raise GitHubWorksurfaceReadError(
            "stale_head_quarantined",
            f"Quarantined stale check run for head {item_sha[:8]}; active head is {expected_head_sha[:8]}.",
        )
    return GitHubCheckRun(
        check_run_id=int(item.get("id") or 0),
        name=sanitize_untrusted_text(item.get("name", "check"), max_len=160),
        status=_normalize_check_status(item.get("status")),
        conclusion=_normalize_check_conclusion(item.get("conclusion")),
        head_sha=item_sha,
        check_app=_extract_check_app(item.get("app")),
        web_url=trusted_github_web_url(
            item.get("html_url") or item.get("details_url"), web_base=web_base
        ),
        started_at=sanitize_untrusted_text(item.get("started_at"), max_len=64) or None,
        completed_at=sanitize_untrusted_text(item.get("completed_at"), max_len=64) or None,
    )


async def fetch_pull_request(
    repo: str,
    pr_number: int,
    *,
    token: str | None,
    api_base: str = DEFAULT_GITHUB_API_BASE,
    web_base: str = DEFAULT_GITHUB_WEB_BASE,
    client: httpx.AsyncClient | None = None,
) -> GitHubLinkedPR:
    """Resolve one explicit pull request directly within the bound repository."""
    owner, name = parse_repo_full_name(repo)
    if pr_number <= 0:
        raise ValueError("pr_number must be positive")
    hydrated = await _hydrate_linked_pr(
        owner,
        name,
        pr_number,
        None,
        linkage_kind="explicit",
        linkage_evidence=f"direct:pr#{pr_number}",
        token=token,
        api_base=api_base,
        web_base=web_base,
        client=client,
    )
    if hydrated is None:
        raise GitHubWorksurfaceReadError(
            "restricted_object",
            f"Pull request #{pr_number} is unavailable or restricted in {owner}/{name}.",
        )
    return hydrated


def _next_check_runs_page(
    current_page: int,
    headers: Mapping[str, str],
    *,
    collected: int,
    page_size: int,
    reported_total: int | None,
) -> tuple[int | None, bool]:
    """Return `(next_page, truncated)` for check-run pagination."""
    next_cursor = _extract_next_page_cursor(headers)
    has_more = bool(next_cursor) or (
        reported_total is not None and collected < reported_total and page_size > 0
    )
    if not has_more:
        return None, False
    if current_page >= _MAX_CHECK_RUN_PAGES:
        return None, True
    if next_cursor and next_cursor.isdigit() and int(next_cursor) > current_page:
        return int(next_cursor), False
    return current_page + 1, False


def _validate_check_run_head(head_sha: str, expected_head_sha: str | None) -> str:
    cleaned_sha = head_sha.strip()
    if not _SHA_RE.fullmatch(cleaned_sha):
        raise ValueError("head_sha must be a 7-64 character hexadecimal commit SHA")
    if expected_head_sha and expected_head_sha.strip().lower() != cleaned_sha.lower():
        raise GitHubWorksurfaceReadError(
            "stale_head_quarantined",
            f"Quarantined check results for head {cleaned_sha[:8]} because active head is {expected_head_sha[:8]}.",
        )
    return cleaned_sha


def _extract_check_runs_page(raw: Any) -> tuple[list[dict[str, Any]], int | None]:
    if not isinstance(raw, dict) or not isinstance(raw.get("check_runs"), list):
        raise GitHubWorksurfaceReadError("network_error", "Unexpected check-runs payload shape.")
    raw_total = raw.get("total_count")
    reported_total = raw_total if isinstance(raw_total, int) and raw_total >= 0 else None
    page_items = [item for item in raw["check_runs"] if isinstance(item, dict)]
    return page_items, reported_total


async def fetch_pr_checks(
    repo: str,
    head_sha: str,
    *,
    token: str | None,
    expected_head_sha: str | None = None,
    api_base: str = DEFAULT_GITHUB_API_BASE,
    web_base: str = DEFAULT_GITHUB_WEB_BASE,
    client: httpx.AsyncClient | None = None,
) -> GitHubChecksSummary:
    """Read all check-run pages for an exact commit `head_sha`, quarantining stale heads."""
    owner, name = parse_repo_full_name(repo)
    cleaned_sha = _validate_check_run_head(head_sha, expected_head_sha)

    runs: list[GitHubCheckRun] = []
    page: int | None = 1
    incomplete = False
    reported_total: int | None = None

    while page is not None:
        raw, headers = await _github_get_json(
            f"/repos/{owner}/{name}/commits/{cleaned_sha}/check-runs",
            token=token,
            params={"per_page": _CHECK_RUNS_PER_PAGE, "page": page},
            api_base=api_base,
            client=client,
        )
        page_items, page_total = _extract_check_runs_page(raw)
        if page_total is not None:
            reported_total = page_total
        runs.extend(
            _project_check_run(
                item,
                fallback_sha=cleaned_sha,
                expected_head_sha=expected_head_sha,
                web_base=web_base,
            )
            for item in page_items
        )
        page, hit_cap = _next_check_runs_page(
            page,
            headers,
            collected=len(runs),
            page_size=len(page_items),
            reported_total=reported_total,
        )
        incomplete = incomplete or hit_cap

    if reported_total is not None and len(runs) < reported_total:
        incomplete = True
    return summarize_checks(cleaned_sha, runs, incomplete=incomplete)


__all__ = [
    "DEFAULT_GITHUB_API_BASE",
    "DEFAULT_GITHUB_WEB_BASE",
    "GITHUB_API_VERSION",
    "CheckConclusion",
    "CheckStatus",
    "ChecksOverallState",
    "GitHubChangedFile",
    "GitHubCheckRun",
    "GitHubChecksSummary",
    "GitHubErrorKind",
    "GitHubIssueSummary",
    "GitHubLinkedPR",
    "GitHubRepoIdentity",
    "GitHubWorksurfaceReadError",
    "fetch_issue_linked_prs",
    "fetch_issues",
    "fetch_pr_checks",
    "fetch_pull_request",
    "fetch_repository",
    "parse_repo_full_name",
    "sanitize_untrusted_text",
    "summarize_checks",
    "trusted_github_web_url",
]
