"""One Builder attempt, start to finish.

What a host calls once it has claimed an Attempt for a Builder Run: verify the
signed grant, open (or start) the working copy in the Run's folder, run the
brief, and shape what happened into the Attempt's result.

The host supplies everything that is its own to decide: the model client
(bound to the Attempt), the version-control backend, the folder, the grant and
the key to verify it with.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from maistro.builders.builder_authority import BuilderAuthority, authorize_builder
from maistro.builders.builder_loop import (
    Builder,
    BuilderBrief,
    BuilderLimits,
    BuilderResult,
    BuilderToolGuard,
)
from maistro.builders.folder_sandbox import FolderSandbox
from maistro.builders.named_ops import BUILDERS_NAMED_OPS_METADATA_KEY
from maistro.security.sentinel.pii_filter import scan_and_redact

if TYPE_CHECKING:
    from datetime import datetime

    from maistro.builders.grants import DelegationGrant, GrantSignatureVerifier
    from maistro.protocols.llm import LLMClient
    from maistro.protocols.version_control import VersionControl, WorkingCopy
    from maistro.security._types import WardenVerdict

#: Key under the Attempt result's metadata for the Builder's own summary.
BUILDER_EVIDENCE_KEY = "builder"


class _Scanner(Protocol):
    async def scan(self, content: str, boundary: str) -> WardenVerdict: ...


class WardenResultGuard:
    """Treats every tool result as untrusted before the model reads it.

    The same rule an Agent applies to its own tool results: a result Warden
    does not find clean is withheld and its flags named; a clean one has
    secrets and personal data redacted. Which calls may run at all is the
    grant's decision, so `before` refuses nothing.
    """

    def __init__(self, warden: _Scanner) -> None:
        self._warden = warden

    async def before(self, tool: str, args: Mapping[str, Any]) -> str | None:
        del tool, args
        return None

    async def after(self, tool: str, result: str) -> str:
        del tool
        verdict = await self._warden.scan(result, "tool_result")
        if not verdict.clean:
            flags = ", ".join(verdict.flags)
            return f"[BLOCKED: tool result contained suspicious content: {flags}]"
        return scan_and_redact(result)[0]


@dataclass(frozen=True)
class BuilderAttempt:
    """What one attempt did, and the authority it did it under."""

    result: BuilderResult
    authority: BuilderAuthority


def open_working_copy(version_control: VersionControl, root: Path) -> WorkingCopy:
    """Start a working copy in an empty or missing folder; reopen one that has work in it.

    A second Attempt of the same Run finds the first one's folder and carries on
    from its last revision instead of starting over.
    """
    if root.is_dir() and any(root.iterdir()):
        return version_control.open(root)
    return version_control.create(root)


async def run_builder_attempt(
    *,
    brief: BuilderBrief,
    grant: DelegationGrant | Mapping[str, Any],
    verifier: GrantSignatureVerifier,
    run_id: str,
    attempt_id: str,
    root: Path,
    llm: LLMClient,
    version_control: VersionControl,
    guard: BuilderToolGuard | None = None,
    limits: BuilderLimits | None = None,
    allowed_models: Collection[str] | None = None,
    on_report: Callable[[str], None] | None = None,
    on_worker_start: Callable[[str], None] | None = None,
    now: datetime | None = None,
) -> BuilderAttempt:
    """Verify the grant, then run the brief in `root` under what it allows.

    Raises `GrantRejectedError` before anything is created on disk if the grant
    does not verify for this Run, Attempt and folder.
    """
    authority = authorize_builder(
        grant, verifier=verifier, run_id=run_id, attempt_id=attempt_id, root=root, now=now
    )
    working_copy = await asyncio.to_thread(open_working_copy, version_control, root)
    builder = Builder(
        llm=llm,
        files=FolderSandbox(working_copy),
        working_copy=working_copy,
        allowed_tools=authority.allowed_tools,
        allowed_models=allowed_models,
        guard=guard,
        limits=_within(limits or BuilderLimits(), authority),
        attempt_id=attempt_id,
        on_report=on_report,
        on_worker_start=on_worker_start,
    )
    return BuilderAttempt(result=await builder.run(brief), authority=authority)


def builder_attempt_result(attempt: BuilderAttempt) -> dict[str, Any]:
    """The Attempt result: `output` for the Run, `metadata` for evidence readers."""
    result = attempt.result
    summary = {
        "finished": result.finished,
        "summary": result.summary,
        "stop_reason": result.stop_reason,
        "reports": list(result.reports),
        "todos": [
            {"todo_id": todo.todo_id, "title": todo.title, "done": todo.done}
            for todo in result.todos
        ],
        "revisions": [
            {"revision_id": revision.revision_id, "summary": revision.summary}
            for revision in result.revisions
        ],
    }
    return {
        "output": summary,
        "metadata": {
            BUILDERS_NAMED_OPS_METADATA_KEY: list(result.events),
            BUILDER_EVIDENCE_KEY: {
                **summary,
                "grant_id": attempt.authority.grant_id,
                "grant_digest": attempt.authority.grant_digest,
                "model_calls": result.model_calls,
                "prompt_tokens": result.prompt_tokens,
                "completion_tokens": result.completion_tokens,
            },
        },
    }


def _within(limits: BuilderLimits, authority: BuilderAuthority) -> BuilderLimits:
    """The caller's limits, tightened to the grant. A grant never loosens them."""
    tokens = [
        cap for cap in (limits.max_total_tokens, authority.max_total_tokens) if cap is not None
    ]
    return replace(
        limits,
        max_runtime_s=min(limits.max_runtime_s, float(authority.max_runtime_s)),
        max_total_tokens=min(tokens) if tokens else None,
    )
