"""Typed error hierarchy for the builders sandbox (SPEC-200).

DEPRECATED (#2824): frozen legacy coding loop. No new consumers. Retirement target: 2026-06-30 (or when consumer migrations land). Migrate to pack-driven lanes / governed one-shot completions; delete once existing consumers are migrated.
"""

from __future__ import annotations


class BuildersSandboxError(Exception):
    """Base for all sandbox errors."""


class SandboxEscapeError(BuildersSandboxError):
    """A path resolved outside the sandbox root."""


class BlockedCommandError(BuildersSandboxError):
    """A shell command matched the blocklist."""


class CommandTimeoutError(BuildersSandboxError):
    """A shell command exceeded its time limit."""


class OutputTruncatedWarning(UserWarning):
    """Command output exceeded the size cap and was truncated."""


class WorkspaceTeardownError(BuildersSandboxError):
    """Worktree cleanup failed (non-fatal; logs and continues)."""


class BuildersModelCallsDisabled(RuntimeError):
    """Builders may not call a model gateway directly (#3385)."""
