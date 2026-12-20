"""Real SpecVerifier and independent read-only Builders verifier.

Preserves :class:`InvariantVerifier` (invariant coverage checking) and adds
the Slice 1A independent read-only verification contract (ADR-121626-c306 /
SPEC-121626-52fd):

- :class:`VerificationVerdict`: closed four-value verdict enum.
- :class:`ReadOnlyVerificationGate` + :class:`PermissionIntersector`:
  permission-intersection gate authorizing read-only tools only and refusing
  mutating tools, effects, and checkpoints.
- :func:`derive_acceptance_criteria`: AC re-derivation from approved
  ``...@AC-...`` references with conflict and unsourced-AC detection.
- :func:`compute_tree_digest`: deterministic SHA-256 over sorted worktree
  files (excluding ``.git``) with realpath containment enforcement.
- :func:`parse_verification_result`: fail-closed single-marker
  ``MAISTRO_RESULT=`` JSON parser.
- :class:`SecondaryVerifyLane` / :class:`SecondaryVerifyLaneRegistry`:
  pluggable ``fast_local``, ``adversarial``, and ``refuter`` hooks.
- :class:`IndependentVerifier` + :class:`VerificationReport`: full read-only
  verification workflow with pre/post ``tree_digest`` tamper detection.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, NoReturn, Protocol, runtime_checkable

from maistro.builders.lane_permissions import intersect_permissions
from maistro.security._types import PermissionTable
from maistro.types.spec import Spec, VerificationResult

VERIFICATION_REPORT_EVIDENCE_KEY = "builders_verification_report"

READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "read_file",
        "list_dir",
        "grep",
        "find_files",
        "run_readonly_check",
    }
)

MUTATING_TOOLS: frozenset[str] = frozenset(
    {
        "write_file",
        "edit_file",
        "delete_file",
        "apply_patch",
        "run_shell",
        "run_command",
        "git_commit",
        "git_push",
        "create_pr",
        "merge_pr",
        "record_effect",
        "record_checkpoint",
    }
)

SECONDARY_VERIFY_LANES: frozenset[str] = frozenset(
    {
        "fast_local",
        "adversarial",
        "refuter",
    }
)

_AC_REF_PATTERN = re.compile(r"^(?P<source>.+?)@(?P<ac>AC-[A-Za-z0-9][A-Za-z0-9._-]*)$")
_MARKER_PATTERN = re.compile(r"MAISTRO_RESULT\s*=")
_HASH_CHUNK_BYTES = 65536


class VerificationVerdict(StrEnum):
    """Typed verification verdicts emitted by an independent verifier."""

    MERGE_READY = "MERGE-READY"
    NEEDS_REPAIR = "NEEDS-REPAIR"
    NEEDS_DEEP_REVIEW = "NEEDS-DEEP-REVIEW"
    BLOCKED = "BLOCKED"


_VERDICT_SEVERITY: dict[VerificationVerdict, int] = {
    VerificationVerdict.MERGE_READY: 0,
    VerificationVerdict.NEEDS_REPAIR: 1,
    VerificationVerdict.NEEDS_DEEP_REVIEW: 2,
    VerificationVerdict.BLOCKED: 3,
}


class VerificationPermissionError(PermissionError):
    """Raised when a verification run attempts a disallowed tool or side effect."""


class VerificationParseError(ValueError):
    """Raised when verifier output violates the single-marker MAISTRO_RESULT contract."""


class WorktreePathEscapeError(ValueError):
    """Raised when a file or symlink under a worktree resolves outside its root."""


class InvariantVerifier:
    """Verifies spec invariants by checking property test coverage."""

    async def verify(self, spec: Spec, stage: str, result: dict[str, Any]) -> VerificationResult:
        total = len(spec.invariants)
        if total == 0:
            return VerificationResult(
                spec_issue_number=spec.issue_number,
                stage=stage,
                passed=True,
                coverage_pct=100.0,
            )

        uncovered = spec.uncovered_invariants
        covered = total - len(uncovered)
        coverage = covered / total * 100.0

        failures = tuple(f"Invariant '{name}' has no property test" for name in uncovered)

        return VerificationResult(
            spec_issue_number=spec.issue_number,
            stage=stage,
            passed=len(uncovered) == 0,
            failures=failures,
            coverage_pct=coverage,
        )


@runtime_checkable
class PermissionIntersector(Protocol):
    """Narrow protocol seam compatible with ``lane_permissions.intersect_permissions``."""

    def __call__(
        self,
        parent: Mapping[str, frozenset[str]],
        lane: Mapping[str, frozenset[str]],
    ) -> dict[str, frozenset[str]]: ...


def intersect_read_only_permissions(
    parent: Mapping[str, frozenset[str]],
    lane: Mapping[str, frozenset[str]],
) -> dict[str, frozenset[str]]:
    """Fail-closed permission intersection: only scopes present in both maps survive."""
    # SECURITY-REVIEW: Permission intersection only narrows authority; keys missing
    # from either parent or lane are dropped rather than inherited.
    return {
        scope: frozenset(parent[scope]) & frozenset(lane[scope])
        for scope in lane
        if scope in parent
    }


def read_only_permission_table(
    roles: frozenset[str],
    *,
    allowed_tools: frozenset[str] = READ_ONLY_TOOLS,
    denied_tools: frozenset[str] = MUTATING_TOOLS,
) -> PermissionTable:
    """Build a fail-closed :data:`PermissionTable` granting *roles* read-only tools only."""
    # SECURITY-REVIEW: Any mutating tool in allowed_tools is rejected fail-closed,
    # and all mutating/denied tools are explicitly bound to empty role sets so
    # lane_permissions.intersect_permissions can never inherit parent grants.
    forbidden = frozenset(allowed_tools) & MUTATING_TOOLS
    if forbidden:
        names = ", ".join(sorted(forbidden))
        raise VerificationPermissionError(
            f"read_only_permission_table refuses mutating tools: {names}"
        )
    grant_roles = frozenset(roles)
    table: PermissionTable = dict.fromkeys(allowed_tools, grant_roles)
    for denied in MUTATING_TOOLS | frozenset(denied_tools):
        if denied not in table:
            table[denied] = frozenset()
    return table


class ReadOnlyVerificationGate:
    """Authorizes read-only tools only and refuses mutations, effects, and checkpoints."""

    def __init__(
        self,
        *,
        allowed_tools: frozenset[str] = READ_ONLY_TOOLS,
        parent_permissions: Mapping[str, frozenset[str]] | None = None,
        intersector: PermissionIntersector = intersect_read_only_permissions,
        permission_table: PermissionTable | None = None,
    ) -> None:
        # SECURITY-REVIEW: Refuse mutating tool names even if supplied via a
        # caller-configured allowlist, and narrow further via PermissionIntersector.
        forbidden = frozenset(allowed_tools) & MUTATING_TOOLS
        if forbidden:
            names = ", ".join(sorted(forbidden))
            raise VerificationPermissionError(
                f"ReadOnlyVerificationGate refuses mutating tools in allowlist: {names}"
            )
        self._configured_tools = frozenset(allowed_tools)
        lane_scope: dict[str, frozenset[str]] = {"tools": self._configured_tools}
        parent_scope: Mapping[str, frozenset[str]] = (
            parent_permissions if parent_permissions is not None else lane_scope
        )
        intersected = intersector(parent_scope, lane_scope)
        self._effective_tools = (
            frozenset(intersected.get("tools", frozenset())) & self._configured_tools
        ) - MUTATING_TOOLS
        self._permission_table: PermissionTable | None = (
            dict(permission_table) if permission_table is not None else None
        )

    @classmethod
    def from_permission_table(
        cls,
        parent: PermissionTable,
        *,
        actor_roles: frozenset[str],
        allowed_tools: frozenset[str] = READ_ONLY_TOOLS,
    ) -> ReadOnlyVerificationGate:
        """Construct a read-only gate directly from a Sentinel :data:`PermissionTable`.

        Delegates permission narrowing to
        :func:`maistro.builders.lane_permissions.intersect_permissions` while
        explicitly binding every non-allowlisted and mutating tool to an empty
        role set so a child verification lane can never widen a parent deny or
        execute any mutating tool.
        """
        # SECURITY-REVIEW: Fail-closed intersection via lane_permissions.intersect_permissions;
        # parent denies (absent keys or empty role sets) and all mutating tools stay denied.
        non_allowlisted_parent_tools = frozenset(parent.keys()) - frozenset(allowed_tools)
        lane_table = read_only_permission_table(
            actor_roles,
            allowed_tools=allowed_tools,
            denied_tools=MUTATING_TOOLS | non_allowlisted_parent_tools,
        )
        effective_table = intersect_permissions(parent, lane_table)
        effective_tools = frozenset(
            tool
            for tool, granted_roles in effective_table.items()
            if tool in allowed_tools
            and tool not in MUTATING_TOOLS
            and bool(granted_roles & actor_roles)
        )
        return cls(
            allowed_tools=allowed_tools,
            parent_permissions={"tools": effective_tools},
            permission_table=effective_table,
        )

    @property
    def effective_tools(self) -> frozenset[str]:
        """Effective read-only tool names after parent/lane permission intersection."""
        return self._effective_tools

    @property
    def permission_table(self) -> PermissionTable | None:
        """Effective intersected :data:`PermissionTable` when built from one."""
        return dict(self._permission_table) if self._permission_table is not None else None

    def is_allowed(self, tool_name: str) -> bool:
        """Return True iff *tool_name* is authorized for read-only verification."""
        return tool_name in self._effective_tools and tool_name not in MUTATING_TOOLS

    def authorize_tool(self, tool_name: str) -> None:
        """Authorize a read-only tool call or raise :class:`VerificationPermissionError`."""
        if not self.is_allowed(tool_name):
            raise VerificationPermissionError(
                f"Tool {tool_name!r} is not permitted under ReadOnlyVerificationGate"
            )

    def record_effect(self, *args: Any, **kwargs: Any) -> NoReturn:
        """Always refuse effect recording inside a read-only verification lane."""
        raise VerificationPermissionError(
            "ReadOnlyVerificationGate forbids record_effect during verification"
        )

    def record_checkpoint(self, *args: Any, **kwargs: Any) -> NoReturn:
        """Always refuse checkpoint recording inside a read-only verification lane."""
        raise VerificationPermissionError(
            "ReadOnlyVerificationGate forbids record_checkpoint during verification"
        )


def _parse_approved_ac_refs(
    approved_source_refs: Sequence[str],
) -> tuple[dict[str, list[str]], list[str]]:
    owners_by_ac: dict[str, list[str]] = {}
    issues: list[str] = []
    for raw_ref in approved_source_refs:
        ref = raw_ref.strip()
        if not ref:
            issues.append("Malformed approved source ref: empty reference")
            continue
        match = _AC_REF_PATTERN.match(ref)
        if match is None:
            issues.append(f"Malformed approved source ref (expected '<source>@AC-<id>'): {ref!r}")
            continue
        source = match.group("source").strip()
        ac_id = match.group("ac").strip()
        owners = owners_by_ac.setdefault(ac_id, [])
        if source not in owners:
            owners.append(source)
    return owners_by_ac, issues


def derive_acceptance_criteria(
    approved_source_refs: Sequence[str],
    declared_ac_ids: Sequence[str],
) -> tuple[tuple[str, ...], list[str]]:
    """Re-derive governing AC IDs from approved ``<source>@AC-<id>`` references.

    Returns ``(derived_ac_ids, issues)`` where *derived_ac_ids* is a sorted
    tuple of unique AC IDs parsed from *approved_source_refs*, and *issues*
    records malformed refs, multi-owner AC conflicts (distinct sources claiming
    the same AC ID), and unsourced declared AC IDs.
    """
    owners_by_ac, issues = _parse_approved_ac_refs(approved_source_refs)

    for ac_id in sorted(owners_by_ac):
        owners = owners_by_ac[ac_id]
        if len(owners) > 1:
            issues.append(f"Multi-owner AC conflict for {ac_id}: {', '.join(owners)}")

    seen_unsourced: set[str] = set()
    for raw_declared in declared_ac_ids:
        ac_id = raw_declared.strip()
        if ac_id and ac_id not in owners_by_ac and ac_id not in seen_unsourced:
            seen_unsourced.add(ac_id)
            issues.append(f"Unsourced declared AC: {ac_id}")

    return tuple(sorted(owners_by_ac)), issues


def _assert_within_worktree(root: Path, candidate: Path, rel_display: str) -> Path:
    """Verify *candidate*'s realpath stays inside *root*; fail closed on escape."""
    # SECURITY-REVIEW: os.path.realpath resolves symlinks even when broken,
    # preventing symlink traversal outside the candidate worktree root.
    resolved = Path(os.path.realpath(candidate))
    if not resolved.is_relative_to(root):
        raise WorktreePathEscapeError(
            f"Worktree entry {rel_display!r} escapes worktree root {root}"
        )
    return resolved


def _collect_worktree_entries(root: Path) -> list[tuple[str, Path, bool]]:
    entries: list[tuple[str, Path, bool]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            if dirname == ".git":
                continue
            dir_entry = current_dir / dirname
            rel_posix = dir_entry.relative_to(root).as_posix()
            _assert_within_worktree(root, dir_entry, rel_posix)
            if os.path.islink(dir_entry):
                entries.append((rel_posix, dir_entry, True))
            else:
                kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            file_entry = current_dir / filename
            rel_posix = file_entry.relative_to(root).as_posix()
            _assert_within_worktree(root, file_entry, rel_posix)
            entries.append((rel_posix, file_entry, os.path.islink(file_entry)))

    entries.sort(key=lambda item: item[0])
    return entries


def _hash_worktree_entry(
    hasher: Any,
    rel_posix: str,
    full_path: Path,
    *,
    is_symlink: bool,
) -> None:
    path_bytes = rel_posix.encode("utf-8")
    if is_symlink:
        target_bytes = os.readlink(full_path).encode("utf-8")
        hasher.update(b"SYMLINK\0")
        hasher.update(str(len(path_bytes)).encode("ascii"))
        hasher.update(b":")
        hasher.update(path_bytes)
        hasher.update(b"\0")
        hasher.update(str(len(target_bytes)).encode("ascii"))
        hasher.update(b":")
        hasher.update(target_bytes)
        hasher.update(b"\n")
        return

    file_size = full_path.stat().st_size
    hasher.update(b"FILE\0")
    hasher.update(str(len(path_bytes)).encode("ascii"))
    hasher.update(b":")
    hasher.update(path_bytes)
    hasher.update(b"\0")
    hasher.update(str(file_size).encode("ascii"))
    hasher.update(b":")
    with full_path.open("rb") as handle:
        while chunk := handle.read(_HASH_CHUNK_BYTES):
            hasher.update(chunk)
    hasher.update(b"\n")


def compute_tree_digest(worktree: Path) -> str:
    """Compute a deterministic SHA-256 digest of all entries under *worktree*.

    Excludes ``.git`` directories, sorts paths deterministically in POSIX form,
    hashes both path names and file bytes with length prefixes, and fails
    closed (:class:`WorktreePathEscapeError`) if any file or symlink resolves
    outside *worktree*.
    """
    # SECURITY-REVIEW: Read-only filesystem walk with followlinks=False and
    # strict realpath containment guarantees tamper detection cannot be bypassed
    # or redirected to files outside the worktree.
    if not worktree.exists() or not worktree.is_dir():
        raise ValueError(f"Worktree does not exist or is not a directory: {worktree}")

    root = Path(os.path.realpath(worktree))
    entries = _collect_worktree_entries(root)
    hasher = hashlib.sha256()
    for rel_posix, full_path, is_symlink in entries:
        _hash_worktree_entry(hasher, rel_posix, full_path, is_symlink=is_symlink)
    return f"sha256:{hasher.hexdigest()}"


@dataclass(frozen=True)
class ParsedVerdict:
    """Validated payload extracted from a single ``MAISTRO_RESULT=`` JSON line."""

    verdict: VerificationVerdict
    findings: tuple[str, ...] = ()
    acceptance: tuple[str, ...] = ()
    summary: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)


def _coerce_string_tuple(value: Any, *, field_name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        stripped = value.strip()
        return (stripped,) if stripped else ()
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        items: list[str] = []
        for elem in value:
            if not isinstance(elem, str):
                raise VerificationParseError(
                    f"MAISTRO_RESULT field {field_name!r} entries must be strings"
                )
            stripped = elem.strip()
            if stripped:
                items.append(stripped)
        return tuple(items)
    raise VerificationParseError(
        f"MAISTRO_RESULT field {field_name!r} must be a string or list of strings"
    )


def _extract_marker_json(text: str) -> dict[str, Any]:
    matches = list(_MARKER_PATTERN.finditer(text))
    if not matches:
        raise VerificationParseError("Missing MAISTRO_RESULT= marker in verifier output")
    if len(matches) > 1:
        raise VerificationParseError(
            f"Expected exactly 1 MAISTRO_RESULT= marker, found {len(matches)}"
        )

    match = matches[0]
    line_start = text.rfind("\n", 0, match.start()) + 1
    line_end = text.find("\n", match.end())
    if line_end == -1:
        line_end = len(text)

    prefix_on_line = text[line_start : match.start()].strip()
    remainder = text[match.end() : line_end].strip()
    if prefix_on_line.startswith("`") and remainder.endswith("`"):
        remainder = remainder[:-1].strip()

    try:
        payload = json.loads(remainder)
    except json.JSONDecodeError as exc:
        raise VerificationParseError(f"Invalid MAISTRO_RESULT JSON payload: {exc.msg}") from exc

    if not isinstance(payload, dict):
        raise VerificationParseError("MAISTRO_RESULT JSON payload must be an object")
    return payload


def _parse_verdict_value(raw_verdict: Any) -> VerificationVerdict:
    if not isinstance(raw_verdict, str):
        raise VerificationParseError("MAISTRO_RESULT missing string 'verdict' field")
    try:
        return VerificationVerdict(raw_verdict.strip())
    except ValueError as exc:
        raise VerificationParseError(
            f"Unknown verification verdict {raw_verdict!r}; expected one of "
            f"{', '.join(v.value for v in VerificationVerdict)}"
        ) from exc


def parse_verification_result(text: str) -> ParsedVerdict:
    """Extract and validate a single ``MAISTRO_RESULT=<json>`` marker from *text*.

    Fails closed (:class:`VerificationParseError`) if zero or more than one
    ``MAISTRO_RESULT=`` markers occur, if JSON decoding fails, if the payload is
    not a JSON object, or if ``verdict`` is not a valid
    :class:`VerificationVerdict`.
    """
    payload = _extract_marker_json(text)
    verdict = _parse_verdict_value(payload.get("verdict"))
    findings = _coerce_string_tuple(payload.get("findings"), field_name="findings")
    acceptance = _coerce_string_tuple(payload.get("acceptance"), field_name="acceptance")

    raw_summary = payload.get("summary", "")
    if raw_summary is None:
        summary = ""
    elif isinstance(raw_summary, str):
        summary = raw_summary.strip()
    else:
        raise VerificationParseError("MAISTRO_RESULT field 'summary' must be a string")

    return ParsedVerdict(
        verdict=verdict,
        findings=findings,
        acceptance=acceptance,
        summary=summary,
        raw=dict(payload),
    )


@dataclass(frozen=True)
class SecondaryLaneResult:
    """Outcome of running an optional secondary verification lane."""

    lane: str
    status: Literal["passed", "failed", "skipped"]
    verdict: VerificationVerdict | None = None
    findings: tuple[str, ...] = ()
    model_ref: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "lane": self.lane,
            "status": self.status,
            "verdict": self.verdict.value if self.verdict is not None else None,
            "findings": list(self.findings),
            "model_ref": self.model_ref,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SecondaryLaneResult:
        raw_verdict = data.get("verdict")
        verdict = VerificationVerdict(raw_verdict) if isinstance(raw_verdict, str) else None
        raw_status = str(data.get("status", "skipped"))
        status: Literal["passed", "failed", "skipped"]
        if raw_status == "passed":
            status = "passed"
        elif raw_status == "failed":
            status = "failed"
        else:
            status = "skipped"
        findings = tuple(str(item) for item in data.get("findings", ()) if str(item))
        model_ref = data.get("model_ref")
        return cls(
            lane=str(data.get("lane", "")),
            status=status,
            verdict=verdict,
            findings=findings,
            model_ref=str(model_ref) if isinstance(model_ref, str) else None,
            detail=str(data.get("detail", "")),
        )


@runtime_checkable
class SecondaryVerifyLane(Protocol):
    """Protocol for pluggable secondary verification lanes."""

    name: str

    async def run(
        self,
        *,
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        primary_verdict: ParsedVerdict,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> SecondaryLaneResult: ...


class SecondaryVerifyLaneRegistry:
    """Registry of optional secondary verify lanes (fast_local, adversarial, refuter)."""

    def __init__(self, hooks: Mapping[str, SecondaryVerifyLane] | None = None) -> None:
        self._hooks: dict[str, SecondaryVerifyLane] = {}
        if hooks is not None:
            for lane_name, hook in hooks.items():
                self.register(lane_name, hook)

    @staticmethod
    def validate_lane_name(lane_name: str) -> str:
        if lane_name not in SECONDARY_VERIFY_LANES:
            allowed = ", ".join(sorted(SECONDARY_VERIFY_LANES))
            raise ValueError(
                f"Unknown secondary verify lane {lane_name!r}; expected one of: {allowed}"
            )
        return lane_name

    def register(self, lane_name: str, hook: SecondaryVerifyLane) -> None:
        self.validate_lane_name(lane_name)
        self._hooks[lane_name] = hook

    def get(self, lane_name: str) -> SecondaryVerifyLane | None:
        self.validate_lane_name(lane_name)
        return self._hooks.get(lane_name)

    async def run_lane(
        self,
        lane_name: str,
        *,
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        primary_verdict: ParsedVerdict,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> SecondaryLaneResult:
        self.validate_lane_name(lane_name)
        hook = self._hooks.get(lane_name)
        if hook is None:
            return SecondaryLaneResult(
                lane=lane_name,
                status="skipped",
                detail=f"Secondary verify lane {lane_name!r} is not registered",
            )
        return await hook.run(
            worktree=worktree,
            gate=gate,
            primary_verdict=primary_verdict,
            derived_acs=derived_acs,
            context=context,
        )


@runtime_checkable
class VerificationRunner(Protocol):
    """Execution callback for the primary read-only verification agent/harness."""

    async def run(
        self,
        *,
        worktree: Path,
        gate: ReadOnlyVerificationGate,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> str: ...


@dataclass(frozen=True)
class VerificationReport:
    """Immutable verification report suitable for canonical Attempt evidence."""

    verdict: VerificationVerdict
    findings: tuple[str, ...]
    acceptance: tuple[str, ...]
    derived_acs: tuple[str, ...]
    ac_issues: tuple[str, ...]
    tree_digest_before: str
    tree_digest_after: str
    tampered: bool
    secondary_lanes: tuple[SecondaryLaneResult, ...] = ()
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-compatible dictionary for Attempt evidence."""
        return {
            "verdict": self.verdict.value,
            "findings": list(self.findings),
            "acceptance": list(self.acceptance),
            "derived_acs": list(self.derived_acs),
            "ac_issues": list(self.ac_issues),
            "tree_digest_before": self.tree_digest_before,
            "tree_digest_after": self.tree_digest_after,
            "tampered": self.tampered,
            "secondary_lanes": [lane.to_dict() for lane in self.secondary_lanes],
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> VerificationReport:
        """Reconstruct a :class:`VerificationReport` from serialized evidence."""
        verdict = VerificationVerdict(str(data["verdict"]))
        lanes_raw = data.get("secondary_lanes", ())
        lanes = tuple(
            SecondaryLaneResult.from_dict(item) for item in lanes_raw if isinstance(item, Mapping)
        )
        return cls(
            verdict=verdict,
            findings=tuple(str(item) for item in data.get("findings", ())),
            acceptance=tuple(str(item) for item in data.get("acceptance", ())),
            derived_acs=tuple(str(item) for item in data.get("derived_acs", ())),
            ac_issues=tuple(str(item) for item in data.get("ac_issues", ())),
            tree_digest_before=str(data.get("tree_digest_before", "")),
            tree_digest_after=str(data.get("tree_digest_after", "")),
            tampered=bool(data.get("tampered", False)),
            secondary_lanes=lanes,
            summary=str(data.get("summary", "")),
        )


def _escalate_verdict(
    current: VerificationVerdict,
    candidate: VerificationVerdict,
) -> VerificationVerdict:
    if _VERDICT_SEVERITY[candidate] > _VERDICT_SEVERITY[current]:
        return candidate
    return current


class IndependentVerifier:
    """Runs fail-closed independent read-only verification over a candidate worktree."""

    def __init__(
        self,
        *,
        runner: VerificationRunner,
        gate: ReadOnlyVerificationGate | None = None,
        lane_registry: SecondaryVerifyLaneRegistry | None = None,
    ) -> None:
        self._runner = runner
        self._gate = gate if gate is not None else ReadOnlyVerificationGate()
        self._lane_registry = (
            lane_registry if lane_registry is not None else SecondaryVerifyLaneRegistry()
        )

    @property
    def gate(self) -> ReadOnlyVerificationGate:
        return self._gate

    @property
    def lane_registry(self) -> SecondaryVerifyLaneRegistry:
        return self._lane_registry

    async def _run_secondary_lanes(
        self,
        enabled_lanes: Sequence[str],
        *,
        worktree: Path,
        primary_verdict: ParsedVerdict,
        derived_acs: tuple[str, ...],
        context: Mapping[str, Any],
    ) -> tuple[list[SecondaryLaneResult], list[str], VerificationVerdict]:
        lane_results: list[SecondaryLaneResult] = []
        findings: list[str] = []
        verdict = primary_verdict.verdict
        for lane_name in enabled_lanes:
            try:
                lane_result = await self._lane_registry.run_lane(
                    lane_name,
                    worktree=worktree,
                    gate=self._gate,
                    primary_verdict=primary_verdict,
                    derived_acs=derived_acs,
                    context=context,
                )
            except VerificationPermissionError as exc:
                lane_result = SecondaryLaneResult(
                    lane=lane_name,
                    status="failed",
                    verdict=VerificationVerdict.BLOCKED,
                    findings=(str(exc),),
                    detail="Permission violation in secondary verify lane",
                )
            lane_results.append(lane_result)
            findings.extend(lane_result.findings)
            if lane_result.verdict is not None:
                verdict = _escalate_verdict(verdict, lane_result.verdict)
            elif lane_result.status == "failed":
                verdict = _escalate_verdict(verdict, VerificationVerdict.NEEDS_DEEP_REVIEW)
        return lane_results, findings, verdict

    async def verify_worktree(
        self,
        worktree: Path,
        *,
        approved_source_refs: Sequence[str] = (),
        declared_ac_ids: Sequence[str] = (),
        enabled_lanes: Sequence[str] = (),
        context: Mapping[str, Any] | None = None,
    ) -> VerificationReport:
        """Verify *worktree* under read-only permissions and immutability checks."""
        for lane_name in enabled_lanes:
            self._lane_registry.validate_lane_name(lane_name)

        derived_acs, ac_issues_list = derive_acceptance_criteria(
            approved_source_refs,
            declared_ac_ids,
        )
        ac_issues = tuple(ac_issues_list)
        ctx: Mapping[str, Any] = dict(context) if context is not None else {}

        tree_digest_before = compute_tree_digest(worktree)

        findings: list[str] = []
        acceptance: tuple[str, ...] = ()
        summary = ""
        parsed: ParsedVerdict | None = None
        verdict = VerificationVerdict.BLOCKED

        try:
            raw_output = await self._runner.run(
                worktree=worktree,
                gate=self._gate,
                derived_acs=derived_acs,
                context=ctx,
            )
            parsed = parse_verification_result(raw_output)
            verdict = parsed.verdict
            findings.extend(parsed.findings)
            acceptance = parsed.acceptance
            summary = parsed.summary
        except (VerificationPermissionError, VerificationParseError) as exc:
            verdict = VerificationVerdict.BLOCKED
            findings.append(str(exc))

        lane_results: list[SecondaryLaneResult] = []
        if parsed is not None and enabled_lanes:
            lane_results, lane_findings, verdict = await self._run_secondary_lanes(
                enabled_lanes,
                worktree=worktree,
                primary_verdict=parsed,
                derived_acs=derived_acs,
                context=ctx,
            )
            findings.extend(lane_findings)

        tree_digest_after = compute_tree_digest(worktree)
        tampered = tree_digest_after != tree_digest_before
        if tampered:
            verdict = VerificationVerdict.BLOCKED
            findings.insert(
                0,
                "Tamper detected: candidate worktree changed during read-only verification "
                f"(before={tree_digest_before}, after={tree_digest_after})",
            )

        if ac_issues:
            findings.extend(ac_issues)
            if verdict is VerificationVerdict.MERGE_READY:
                verdict = VerificationVerdict.BLOCKED

        return VerificationReport(
            verdict=verdict,
            findings=tuple(findings),
            acceptance=acceptance,
            derived_acs=derived_acs,
            ac_issues=ac_issues,
            tree_digest_before=tree_digest_before,
            tree_digest_after=tree_digest_after,
            tampered=tampered,
            secondary_lanes=tuple(lane_results),
            summary=summary,
        )
