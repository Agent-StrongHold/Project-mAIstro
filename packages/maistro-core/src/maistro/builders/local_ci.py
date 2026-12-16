"""Local CI check-map loader and fail-closed runner (SPEC-121626-52fd @AC-13).

Loads declarative ``ci-check-map.json`` parity checks confined strictly within
the repository root, executes each check with fixed argv lists (never
``shell=True``), handles timeouts cleanly, and fails closed on ``blocked``
checks unless explicitly allowed.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, runtime_checkable

CheckStatus = Literal["pass", "fail", "blocked", "timeout", "skip"]

_MAX_MESSAGE_CHARS = 2000


class LocalCiConfigError(ValueError):
    """Raised fail-closed when a ci-check-map definition is invalid or escapes repo_root."""


@dataclass(frozen=True)
class CheckSpec:
    """Declarative specification for one local CI parity check."""

    name: str
    cwd: Path
    cmd: tuple[str, ...]
    timeout_s: float = 300.0
    blocked: bool = False
    reason: str = ""


@dataclass(frozen=True)
class CheckResult:
    """Outcome of executing or short-circuiting one :class:`CheckSpec`."""

    name: str
    status: CheckStatus
    duration_s: float
    returncode: int | None
    message: str


@dataclass(frozen=True)
class LocalCiReport:
    """Aggregate report for a local CI profile execution."""

    profile: str
    results: tuple[CheckResult, ...]
    allow_blocked: bool = False

    @property
    def ok(self) -> bool:
        """Return True iff all checks passed/skipped; ``blocked`` fails closed by default."""
        acceptable: set[CheckStatus] = {"pass", "skip"}
        if self.allow_blocked:
            acceptable.add("blocked")
        return all(result.status in acceptable for result in self.results)


@runtime_checkable
class CheckRunner(Protocol):
    """Pluggable command execution callback for :func:`run_local_ci`."""

    def __call__(self, spec: CheckSpec) -> CheckResult: ...


def _resolve_confined_cwd(raw_cwd: object, *, repo_root: Path, check_name: str) -> Path:
    # SECURITY-REVIEW: Resolve both repo_root and candidate cwd via
    # os.path.realpath so symlinks or `..` segments cannot escape repo_root.
    if not isinstance(raw_cwd, str) or not raw_cwd.strip():
        raise LocalCiConfigError(f"Check {check_name!r} cwd must be a non-empty string")
    if "\x00" in raw_cwd:
        raise LocalCiConfigError(f"Check {check_name!r} cwd contains NUL byte")
    resolved_root = Path(os.path.realpath(repo_root))
    candidate = Path(raw_cwd)
    joined = candidate if candidate.is_absolute() else resolved_root / candidate
    resolved_cwd = Path(os.path.realpath(joined))
    if not resolved_cwd.is_relative_to(resolved_root):
        raise LocalCiConfigError(
            f"Check {check_name!r} cwd {raw_cwd!r} escapes repo_root {resolved_root}"
        )
    return resolved_cwd


def _validate_argv_token(token: object, *, check_name: str) -> str:
    if not isinstance(token, str) or not token.strip() or "\x00" in token:
        raise LocalCiConfigError(
            f"Check {check_name!r} cmd entries must be non-empty strings without NUL bytes"
        )
    return token


def _validate_argv_sequence(raw_cmd: object, *, check_name: str) -> tuple[str, ...]:
    if isinstance(raw_cmd, (str, bytes)) or not isinstance(raw_cmd, Sequence):
        raise LocalCiConfigError(
            f"Check {check_name!r} cmd must be an argv list of strings, not {type(raw_cmd).__name__}"
        )
    return tuple(_validate_argv_token(token, check_name=check_name) for token in raw_cmd)


def _parse_argv(raw_cmd: object, *, blocked: bool, check_name: str) -> tuple[str, ...]:
    if raw_cmd is None:
        if blocked:
            return ()
        raise LocalCiConfigError(f"Check {check_name!r} requires a non-empty argv list")
    argv = _validate_argv_sequence(raw_cmd, check_name=check_name)
    if not blocked and not argv:
        raise LocalCiConfigError(f"Check {check_name!r} cmd must be non-empty when not blocked")
    return argv


def _parse_timeout(raw_timeout: object, *, check_name: str) -> float:
    if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
        raise LocalCiConfigError(f"Check {check_name!r} timeout_s must be a positive number")
    timeout = float(raw_timeout)
    if not math.isfinite(timeout) or timeout <= 0.0:
        raise LocalCiConfigError(f"Check {check_name!r} timeout_s must be finite and positive")
    return timeout


def _parse_check_entry(name: str, entry: object, *, repo_root: Path) -> CheckSpec:
    clean_name = name.strip()
    if not clean_name:
        raise LocalCiConfigError("Check name must be non-empty")
    if not isinstance(entry, Mapping):
        raise LocalCiConfigError(f"Check {clean_name!r} definition must be a JSON object")

    raw_blocked = entry.get("blocked", False)
    if not isinstance(raw_blocked, bool):
        raise LocalCiConfigError(f"Check {clean_name!r} blocked flag must be a boolean")

    raw_reason = entry.get("reason", "")
    if not isinstance(raw_reason, str):
        raise LocalCiConfigError(f"Check {clean_name!r} reason must be a string")

    cwd = _resolve_confined_cwd(entry.get("cwd", "."), repo_root=repo_root, check_name=clean_name)
    cmd = _parse_argv(entry.get("cmd"), blocked=raw_blocked, check_name=clean_name)
    timeout_s = _parse_timeout(entry.get("timeout_s", 300.0), check_name=clean_name)

    return CheckSpec(
        name=clean_name,
        cwd=cwd,
        cmd=cmd,
        timeout_s=timeout_s,
        blocked=raw_blocked,
        reason=raw_reason.strip(),
    )


def load_check_map(path: Path, *, repo_root: Path) -> dict[str, CheckSpec]:
    """Load and validate a local CI check-map JSON file confined to *repo_root*."""
    if not repo_root.exists() or not repo_root.is_dir():
        raise LocalCiConfigError(f"repo_root does not exist or is not a directory: {repo_root}")
    try:
        raw_text = path.read_text(encoding="utf-8")
        parsed: Any = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        raise LocalCiConfigError(f"Failed to read check map {path}: {exc}") from exc

    if not isinstance(parsed, Mapping):
        raise LocalCiConfigError("Check map root must be a JSON object")

    raw_checks: Any = parsed["checks"] if "checks" in parsed and len(parsed) <= 2 else parsed
    if not isinstance(raw_checks, Mapping):
        raise LocalCiConfigError("Check map 'checks' entry must be a JSON object")

    specs: dict[str, CheckSpec] = {}
    for name, entry in raw_checks.items():
        if not isinstance(name, str):
            raise LocalCiConfigError("Check map keys must be strings")
        spec = _parse_check_entry(name, entry, repo_root=repo_root)
        specs[spec.name] = spec
    return specs


def _truncate_message(stdout: str, stderr: str) -> str:
    combined = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part).strip()
    if len(combined) <= _MAX_MESSAGE_CHARS:
        return combined
    return combined[:_MAX_MESSAGE_CHARS] + "...[truncated]"


def _default_subprocess_runner(spec: CheckSpec) -> CheckResult:
    # SECURITY-REVIEW: Fixed argv list with shell=False inside a cwd already
    # validated to reside within repo_root.
    start = time.monotonic()
    try:
        proc = subprocess.run(
            list(spec.cmd),
            cwd=str(spec.cwd),
            capture_output=True,
            text=True,
            check=False,
            timeout=spec.timeout_s,
            shell=False,
        )
    except subprocess.TimeoutExpired as exc:
        duration = time.monotonic() - start
        out = (
            exc.stdout.decode("utf-8", errors="replace")
            if isinstance(exc.stdout, bytes)
            else (exc.stdout or "")
        )
        err = (
            exc.stderr.decode("utf-8", errors="replace")
            if isinstance(exc.stderr, bytes)
            else (exc.stderr or "")
        )
        detail = _truncate_message(out, err) or f"Timed out after {spec.timeout_s}s"
        return CheckResult(
            name=spec.name,
            status="timeout",
            duration_s=duration,
            returncode=None,
            message=detail,
        )
    except OSError as exc:
        duration = time.monotonic() - start
        return CheckResult(
            name=spec.name,
            status="fail",
            duration_s=duration,
            returncode=None,
            message=f"Failed to launch check {spec.name!r}: {exc}",
        )

    duration = time.monotonic() - start
    status: CheckStatus = "pass" if proc.returncode == 0 else "fail"
    return CheckResult(
        name=spec.name,
        status=status,
        duration_s=duration,
        returncode=proc.returncode,
        message=_truncate_message(proc.stdout, proc.stderr),
    )


def run_local_ci(
    specs: Mapping[str, CheckSpec] | Sequence[CheckSpec],
    *,
    profile: str = "default",
    runner: CheckRunner | None = None,
    allow_blocked: bool = False,
) -> LocalCiReport:
    """Execute local CI checks with fixed argv lists and fail-closed blocked handling."""
    spec_list = list(specs.values()) if isinstance(specs, Mapping) else list(specs)
    effective_runner = runner if runner is not None else _default_subprocess_runner
    results: list[CheckResult] = []

    for spec in spec_list:
        if spec.blocked:
            results.append(
                CheckResult(
                    name=spec.name,
                    status="blocked",
                    duration_s=0.0,
                    returncode=None,
                    message=spec.reason or f"Check {spec.name!r} is marked blocked",
                )
            )
            continue
        results.append(effective_runner(spec))

    return LocalCiReport(
        profile=profile,
        results=tuple(results),
        allow_blocked=allow_blocked,
    )


__all__ = [
    "CheckResult",
    "CheckRunner",
    "CheckSpec",
    "CheckStatus",
    "LocalCiConfigError",
    "LocalCiReport",
    "load_check_map",
    "run_local_ci",
]
