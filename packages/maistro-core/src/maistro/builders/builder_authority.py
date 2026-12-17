"""What one Builder attempt may do, read from a signed delegation grant.

A Builder never decides its own authority. The host issues a
`DelegationGrant` for one Run, one Attempt and one folder, signs it with a key
only the host holds, and the Builder is started from what `authorize_builder`
reads back out of the verified grant: which tools, for how long, and for how
many tokens. A grant that is unsigned, signed with another key, expired, or
issued for a different Run, Attempt or folder is rejected, and nothing runs.

The signing key is a file the host creates on first use
(`load_or_create_grant_key`), readable by its owner only.
"""

from __future__ import annotations

import contextlib
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from maistro.builders.builder_loop import BUILDER_TOOLS
from maistro.builders.grants import (
    DelegationGrant,
    GrantCostBudget,
    GrantLease,
    GrantRejectedError,
    GrantScope,
    GrantSignatureVerifier,
    grant_digest,
    sign_delegation_grant,
    validate_delegation_grant,
)

GRANT_KEY_FILENAME = "builder_grant.key"
TOKEN_UNIT = "tokens"
_KEY_BYTES = 32
_KEY_FILE_MODE = 0o600


@dataclass(frozen=True)
class BuilderAuthority:
    """The verified envelope one Builder attempt runs inside."""

    grant_id: str
    grant_digest: str
    allowed_tools: tuple[str, ...]
    max_runtime_s: int
    max_total_tokens: int | None


def load_or_create_grant_key(key_dir: Path) -> bytes:
    """Return the host's grant-signing key, creating it on first use.

    Creation is atomic: the key is written to a private temporary file and
    linked into place, so two processes starting together end up with the same
    key rather than each signing with its own.
    """
    key_dir.mkdir(parents=True, exist_ok=True)
    path = key_dir / GRANT_KEY_FILENAME
    if not path.exists():
        staged = key_dir / f"{GRANT_KEY_FILENAME}.{secrets.token_hex(8)}.tmp"
        descriptor = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _KEY_FILE_MODE)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(secrets.token_bytes(_KEY_BYTES))
            # Losing the race means another process created the key first: use theirs.
            with contextlib.suppress(FileExistsError):
                os.link(staged, path)
        finally:
            staged.unlink(missing_ok=True)
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise PermissionError(f"{path} must be readable by its owner only")
    key = path.read_bytes()
    if len(key) < _KEY_BYTES:
        raise ValueError(f"{path} does not hold a {_KEY_BYTES}-byte key")
    return key


def issue_builder_grant(
    *,
    key: bytes,
    run_id: str,
    attempt_id: str,
    root: Path,
    worker_identity: str,
    max_runtime_s: int,
    max_total_tokens: int,
    allowed_tools: tuple[str, ...] = BUILDER_TOOLS,
    now: datetime | None = None,
) -> DelegationGrant:
    """Issue and sign the grant for one Builder attempt in one folder."""
    issued_at = now if now is not None else datetime.now(UTC)
    grant = DelegationGrant(
        grant_id=f"builder:{attempt_id}",
        run_id=run_id,
        attempt_id=attempt_id,
        worker_identity=worker_identity,
        allowed_tools=allowed_tools,
        scope=GrantScope(filesystem_roots=(str(root.resolve()),)),
        max_cost=GrantCostBudget(amount=max_total_tokens, currency_or_unit=TOKEN_UNIT),
        max_runtime_s=max_runtime_s,
        lease=GrantLease(expires_at=issued_at + timedelta(seconds=max_runtime_s)),
    )
    return sign_delegation_grant(grant, key=key)


def authorize_builder(
    grant: DelegationGrant | Mapping[str, Any],
    *,
    verifier: GrantSignatureVerifier,
    run_id: str,
    attempt_id: str,
    root: Path,
    now: datetime | None = None,
) -> BuilderAuthority:
    """Verify `grant` for this Run, Attempt and folder, or raise `GrantRejectedError`."""
    # SECURITY-REVIEW: the verifier is required here, so a grant with no
    # signature is rejected by `validate_delegation_grant` rather than accepted.
    if verifier is None:
        raise GrantRejectedError("a Builder grant must be verified; no verifier was given")
    validated = validate_delegation_grant(grant, now=now, signature_verifier=verifier)
    if validated.run_id != run_id or validated.attempt_id != attempt_id:
        raise GrantRejectedError("the grant was issued for a different Run or Attempt")
    folder = root.resolve()
    if not any(_contains(Path(granted), folder) for granted in validated.scope.filesystem_roots):
        raise GrantRejectedError("the grant does not cover the Builder's folder")
    tools = tuple(tool for tool in BUILDER_TOOLS if tool in validated.allowed_tools)
    if not tools:
        raise GrantRejectedError("the grant allows no Builder tool")
    budget = validated.max_cost
    return BuilderAuthority(
        grant_id=validated.grant_id,
        grant_digest=grant_digest(validated),
        allowed_tools=tools,
        max_runtime_s=validated.max_runtime_s,
        max_total_tokens=int(budget.amount) if budget.currency_or_unit == TOKEN_UNIT else None,
    )


def _contains(granted: Path, folder: Path) -> bool:
    return granted.is_absolute() and folder.is_relative_to(granted.resolve())
