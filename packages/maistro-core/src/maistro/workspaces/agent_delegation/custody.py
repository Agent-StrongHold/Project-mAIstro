"""Server-held delegation keys, short-lived chains and durable opt-outs (#3373).

One Ed25519 key is minted per user and per delegated agent. Private material
is encrypted with deployment key material that is not stored in the database.
The runtime signs only capability links and possession proofs. Callers never
receive a private key, and there is no interface for signing arbitrary bytes.

Chains last 24 hours and renew after 12 while the grant stays live and the
user has not opted out. A rotated user key stays trusted for one chain
lifetime so chains issued before the rotation can finish.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from cryptography.fernet import Fernet, InvalidToken

from maistro.events.envelope import EventEnvelope
from maistro.workspaces.agent_delegation.custody_rows import (
    ChainRow,
    CustodyBackend,
    KeyRow,
    MemoryCustodyRows,
    PostgresCustodyRows,
    SqliteCustodyRows,
)
from maistro.workspaces.agent_delegation.identity import AgentId, is_agent_id
from maistro.workspaces.agent_delegation.model import WorkshopAgentAlreadyDelegated
from maistro.workspaces.authorization import WorkspaceAction, WorkspaceAuthorizer

if TYPE_CHECKING:
    from maistro.workspaces.agent_delegation.capability import (
        CapabilityProof,
        SignedCapabilityLink,
    )

logger = logging.getLogger(__name__)

CHAIN_TTL_SECONDS = 24 * 60 * 60
RENEW_AFTER_SECONDS = 12 * 60 * 60
KEY_ENV = "MAISTRO_DELEGATION_KEY"
KEY_FILE_ENV = "MAISTRO_DELEGATION_KEY_FILE"
SEED_ENV = "MAISTRO_DELEGATION_SEED_DERIVATION"
DEFAULT_ON_ENV = "MAISTRO_AGENT_ACCESS_DEFAULT_ON"

SubjectKind = Literal["user", "agent"]

ISSUED_EVENT = "delegation_key.issued"
ROTATED_EVENT = "delegation_key.rotated"
CHAIN_ISSUED_EVENT = "delegation_chain.issued"
CHAIN_RENEWED_EVENT = "delegation_chain.renewed"
OPT_OUT_EVENT = "delegation_access.opted_out"
OPT_IN_EVENT = "delegation_access.restored"


class CustodyError(RuntimeError):
    """Delegation custody cannot be used. The message is safe for operators."""


def load_deployment_key() -> bytes | None:
    """Return the Fernet deployment key, or None when custody is not configured.

    Raises :class:`CustodyError` when material is present but unusable, or when
    seed derivation is requested. Seed derivation stays off: the Conductor
    paths already assigned are not a per-user delegation root.
    """
    if os.environ.get(SEED_ENV, "").strip() not in ("", "0", "false"):
        raise CustodyError(
            "seed derivation for delegation keys is not enabled; "
            "leave MAISTRO_DELEGATION_SEED_DERIVATION unset and configure a "
            "standalone deployment key"
        )
    inline = os.environ.get(KEY_ENV, "").strip()
    path = os.environ.get(KEY_FILE_ENV, "").strip()
    if inline and path:
        raise CustodyError(f"set only one of {KEY_ENV} and {KEY_FILE_ENV}")
    raw = inline
    if path:
        try:
            raw = Path(path).expanduser().read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise CustodyError(f"{KEY_FILE_ENV} could not be read") from exc
    if not raw:
        return None
    try:
        Fernet(raw.encode("ascii"))
    except (ValueError, TypeError) as exc:
        raise CustodyError("delegation deployment key is not a Fernet key") from exc
    return raw.encode("ascii")


def default_on_enabled() -> bool:
    return os.environ.get(DEFAULT_ON_ENV, "").strip().lower() in {"1", "true", "yes"}


@dataclass(frozen=True)
class PublicKeyView:
    subject_kind: SubjectKind
    subject_id: str
    public_key: str
    status: str
    retire_after: str | None


def _now() -> datetime:
    return datetime.now(UTC)


def _link_dict(link: SignedCapabilityLink) -> dict[str, object]:
    return {**link.public_dict(), "signature": link.signature.hex()}


def _link_from(data: dict[str, Any]) -> SignedCapabilityLink:
    from maistro.workspaces.agent_delegation.capability import SignedCapabilityLink

    return SignedCapabilityLink(
        iss=str(data["iss"]),
        sub=str(data["sub"]),
        cap=frozenset(str(item) for item in data["cap"]),
        grant_id=str(data["grant_id"]),
        workspace_id=str(data["workspace_id"]),
        agent_principal_id=str(data["agent_principal_id"]),
        exp=int(data["exp"]),
        signature=bytes.fromhex(str(data["signature"])),
    )


class DelegationCustody:
    """Mint, hold, renew and use the deployment's delegation keys."""

    def __init__(
        self,
        rows: CustodyBackend,
        *,
        deployment_key: bytes,
        grant_store: Any,
        workspace_store: Any,
        event_store: Any = None,
    ) -> None:
        self._rows = rows
        self._fernet = Fernet(deployment_key)
        self._grants = grant_store
        self._workspaces = workspace_store
        self._events = event_store
        self._roots: dict[str, frozenset[bytes]] = {}

    async def ensure_schema(self) -> None:
        await self._rows.ensure_schema()
        await self._refuse_undecryptable()

    async def _refuse_undecryptable(self) -> None:
        # A wrong deployment key must fail at wiring, before any admission.
        sample = await self._rows.any_ciphertext()
        if sample is None:
            return
        self._decrypt(sample)

    def trusted_root_keys(self, principal_id: str) -> frozenset[bytes]:
        return self._roots.get(principal_id, frozenset())

    async def reload_trusted_roots(self, principal_id: str) -> None:
        await self._expire_retired(principal_id)
        trusted: set[bytes] = set()
        now = _now()
        for row in await self._rows.keys("user", principal_id):
            if row.status == "current" or (
                row.status == "retiring"
                and row.retire_after is not None
                and datetime.fromisoformat(row.retire_after) > now
            ):
                trusted.add(bytes.fromhex(row.public_key))
        self._roots[principal_id] = frozenset(trusted)

    async def public_keys(self, user_id: str) -> list[PublicKeyView]:
        await self.ensure_user_key(user_id)
        return [
            PublicKeyView("user", user_id, row.public_key, row.status, row.retire_after)
            for row in await self._rows.keys("user", user_id)
            if row.status != "retired"
        ]

    async def ensure_user_key(self, user_id: str) -> PublicKeyView:
        return await self._ensure_key("user", user_id)

    async def ensure_agent_key(self, agent_id: str) -> PublicKeyView:
        return await self._ensure_key("agent", agent_id)

    async def rotate_user_key(self, user_id: str) -> PublicKeyView:
        retire_after = (_now() + timedelta(seconds=CHAIN_TTL_SECONDS)).isoformat()
        async with self._rows.write(f"user:{user_id}") as rows:
            current = await self._current("user", user_id, rows)
            if current is not None:
                await rows.retire_key(current.key_id, status="retiring", retire_after=retire_after)
            created = await self._insert_key("user", user_id, rows)
        await self._audit(
            ROTATED_EVENT,
            user_id,
            {"public_key": created.public_key, "user_id": user_id},
        )
        await self.reload_trusted_roots(user_id)
        return created

    async def issue_chain(self, grant: Any) -> tuple[SignedCapabilityLink, ...]:
        return await self._chain_for(grant, renew=False)

    async def renew_chain(self, grant: Any) -> tuple[SignedCapabilityLink, ...]:
        return await self._chain_for(grant, renew=True)

    async def current_chain(self, grant_id: str) -> tuple[SignedCapabilityLink, ...] | None:
        row = await self._rows.chain(grant_id)
        if row is None:
            return None
        payload = json.loads(row.payload)
        return tuple(_link_from(item) for item in payload)

    async def current_chain_record(self, grant_id: str) -> list[dict[str, object]] | None:
        chain = await self.current_chain(grant_id)
        if chain is None:
            return None
        from maistro.workspaces.agent_delegation.capability import chain_provenance

        return chain_provenance(chain)

    async def admit_proof(
        self,
        grant: Any,
        *,
        action: str,
        project_id: str,
        run_id: str | None = None,
        request_digest: str | None = None,
    ) -> CapabilityProof:
        from maistro.workspaces.agent_delegation.capability import build_capability_proof

        chain = await self.renew_chain(grant)
        private = await self._private("agent", grant.agent_principal_id)
        return build_capability_proof(
            lambda message: _sign(private, message),
            chain,
            action=action,
            project_id=project_id,
            run_id=run_id,
            request_digest=request_digest,
        )

    async def require_owner(self, user_id: str, workspace_id: str) -> None:
        await WorkspaceAuthorizer(self._workspaces).require(
            user_id, workspace_id, WorkspaceAction.ADMINISTER
        )

    async def opted_out(self, user_id: str, workspace_id: str) -> bool:
        return await self._rows.opted_out(user_id, workspace_id)

    async def set_access(self, user_id: str, workspace_id: str, *, enabled: bool) -> None:
        await WorkspaceAuthorizer(self._workspaces).require(
            user_id, workspace_id, WorkspaceAction.ADMINISTER
        )
        if enabled:
            async with self._rows.write(f"access:{user_id}:{workspace_id}") as rows:
                await rows.set_opt_out(user_id, workspace_id, None)
            await self._audit(
                OPT_IN_EVENT, user_id, {"workspace_id": workspace_id, "user_id": user_id}
            )
            if default_on_enabled():
                await self._ensure_workspace_access(user_id, workspace_id)
            return
        async with self._rows.write(f"access:{user_id}:{workspace_id}") as rows:
            await rows.set_opt_out(user_id, workspace_id, _now().isoformat())
        await self._revoke_workspace_grants(user_id, workspace_id)
        await self._audit(
            OPT_OUT_EVENT, user_id, {"workspace_id": workspace_id, "user_id": user_id}
        )

    async def _revoke_workspace_grants(self, user_id: str, workspace_id: str) -> None:
        """Revoke every live grant this user issued in the Workspace, including task agents."""
        for grant in await self._grants.list(workspace_id, principal_id=user_id):
            if grant.active and grant.granted_by == user_id:
                await self._grants.revoke(
                    workspace_id=workspace_id,
                    agent_principal_id=grant.agent_principal_id,
                    principal_id=user_id,
                )

    async def reconcile_user(self, user_id: str) -> None:
        """Grant default access in owned Workspaces the user has not turned off."""
        if not default_on_enabled():
            return
        for workspace in await self._workspaces.list_for_user(user_id):
            membership = await self._workspaces.get_membership(
                workspace.workspace_id, user_id=user_id, principal_id=user_id
            )
            if membership is None or not membership.can_administer:
                continue
            if await self.opted_out(user_id, workspace.workspace_id):
                continue
            await self._ensure_workspace_access(user_id, workspace.workspace_id)

    async def _ensure_workspace_access(self, user_id: str, workspace_id: str) -> None:
        if await self.opted_out(user_id, workspace_id):
            return
        await self.ensure_user_key(user_id)
        agent = await self._grants.agents.ensure_persistent(user_id, workspace_id)
        await self.ensure_agent_key(agent.agent_id)
        active = await self._grants.get_active(workspace_id, agent.agent_id)
        if active is None:
            try:
                active = await self._grants.grant(
                    workspace_id=workspace_id,
                    agent_principal_id=agent.agent_id,
                    principal_id=user_id,
                    provenance={"granted_via": "delegation-custody/default-on"},
                )
            except WorkshopAgentAlreadyDelegated:
                active = await self._grants.get_active(workspace_id, agent.agent_id)
        if active is not None:
            await self.issue_chain(active)

    async def _chain_for(self, grant: Any, *, renew: bool) -> tuple[SignedCapabilityLink, ...]:
        if grant.revoked_at is not None:
            raise CustodyError("a revoked grant cannot renew a chain")
        if await self.opted_out(grant.granted_by, grant.workspace_id):
            raise CustodyError("access is turned off for this Workspace")
        live = await self._grants.get_active(grant.workspace_id, grant.agent_principal_id)
        if live is None or live.grant_id != grant.grant_id:
            raise CustodyError("a revoked grant cannot renew a chain")
        await self.ensure_user_key(grant.granted_by)
        await self.ensure_agent_key(grant.agent_principal_id)
        now = int(time.time())
        kept, minted, wrote, renewed = await self._write_chain(grant, now=now, renew=renew)
        if kept is not None:
            return kept
        if wrote and minted is not None:
            event = CHAIN_RENEWED_EVENT if renewed else CHAIN_ISSUED_EVENT
            expires = minted[0].exp
            await self._audit(
                event,
                grant.granted_by,
                {
                    "grant_id": grant.grant_id,
                    "expires_at": expires,
                    "workspace_id": grant.workspace_id,
                    "agent_principal_id": grant.agent_principal_id,
                    "granted_by": grant.granted_by,
                },
            )
            return minted
        winner = await self.current_chain(grant.grant_id)
        if winner is None:
            raise CustodyError("chain renewal did not produce a current chain")
        return winner

    async def _write_chain(
        self, grant: Any, *, now: int, renew: bool
    ) -> tuple[
        tuple[SignedCapabilityLink, ...] | None,
        tuple[SignedCapabilityLink, ...] | None,
        bool,
        bool,
    ]:
        async with self._rows.write(f"chain:{grant.grant_id}") as rows:
            existing = await rows.chain(grant.grant_id)
            kept = _reusable(existing, now=now, renew=renew)
            if kept is not None:
                return kept, None, False, existing is not None
            minted = await self._mint(grant, now, rows)
            generation = 1 if existing is None else existing.generation + 1
            row = ChainRow(
                grant.grant_id,
                generation,
                minted[0].exp,
                json.dumps([_link_dict(link) for link in minted], separators=(",", ":")),
            )
            expected = None if existing is None else existing.generation
            wrote = await rows.replace_chain(row, expected=expected)
            return None, minted, wrote, existing is not None

    async def _mint(
        self, grant: Any, now: int, rows: CustodyBackend
    ) -> tuple[SignedCapabilityLink, ...]:
        user = await self._current_required("user", grant.granted_by, rows)
        agent = await self._current_required("agent", grant.agent_principal_id, rows)
        from maistro.workspaces.agent_delegation.capability import (
            ROOT_CAPABILITIES,
            issue_capability_link,
        )

        user_private = self._decrypt(user.encrypted_private)
        exp = now + CHAIN_TTL_SECONDS
        root = issue_capability_link(
            lambda message: _sign(user_private, message),
            iss=user.public_key,
            sub=agent.public_key,
            cap=ROOT_CAPABILITIES,
            grant_id=grant.grant_id,
            workspace_id=grant.workspace_id,
            agent_principal_id=grant.agent_principal_id,
            exp=exp,
        )
        return (root,)

    async def _ensure_key(self, kind: SubjectKind, subject: str) -> PublicKeyView:
        created: PublicKeyView | None = None
        async with self._rows.write(f"{kind}:{subject}") as rows:
            current = await self._current(kind, subject, rows)
            if current is None:
                created = await self._insert_key(kind, subject, rows)
            else:
                return PublicKeyView(kind, subject, current.public_key, current.status, None)
        assert created is not None
        payload: dict[str, object] = {
            "subject_kind": kind,
            "subject_id": subject,
            "public_key": created.public_key,
        }
        if kind == "agent" and is_agent_id(subject):
            parsed = AgentId.parse(subject)
            payload["user_id"] = parsed.user_id
            payload["agent_principal_id"] = subject
            if parsed.workspace_id is not None:
                payload["workspace_id"] = parsed.workspace_id
        elif kind == "user":
            payload["user_id"] = subject
        await self._audit(ISSUED_EVENT, subject, payload)
        return created

    async def _insert_key(
        self, kind: SubjectKind, subject: str, rows: CustodyBackend
    ) -> PublicKeyView:
        from nacl.signing import SigningKey

        signing = SigningKey.generate()
        public = bytes(signing.verify_key).hex()
        row = KeyRow(
            key_id=uuid.uuid4().hex,
            subject_kind=kind,
            subject_id=subject,
            public_key=public,
            encrypted_private=self._fernet.encrypt(bytes(signing)).decode("ascii"),
            status="current",
            created_at=_now().isoformat(),
            retire_after=None,
        )
        if not await rows.insert_key(row):
            current = await self._current(kind, subject, rows)
            if current is None:
                raise CustodyError("delegation key could not be stored")
            return PublicKeyView(kind, subject, current.public_key, current.status, None)
        return PublicKeyView(kind, subject, public, "current", None)

    async def _current(
        self, kind: str, subject: str, rows: CustodyBackend | None = None
    ) -> KeyRow | None:
        backend = self._rows if rows is None else rows
        for row in await backend.keys(kind, subject):
            if row.status == "current":
                return row
        return None

    async def _current_required(
        self, kind: str, subject: str, rows: CustodyBackend | None = None
    ) -> KeyRow:
        row = await self._current(kind, subject, rows)
        if row is None:
            raise CustodyError("delegation key is missing")
        return row

    async def _private(self, kind: str, subject: str) -> bytes:
        row = await self._current_required(kind, subject)
        return self._decrypt(row.encrypted_private)

    def _decrypt(self, token: str) -> bytes:
        try:
            return self._fernet.decrypt(token.encode("ascii"))
        except (InvalidToken, ValueError) as exc:
            raise CustodyError("delegation deployment key cannot decrypt stored keys") from exc

    async def _expire_retired(self, user_id: str) -> None:
        now = _now()
        for row in await self._rows.keys("user", user_id):
            if row.status != "retiring" or row.retire_after is None:
                continue
            if datetime.fromisoformat(row.retire_after) <= now:
                async with self._rows.write(f"user:{user_id}") as rows:
                    await rows.retire_key(
                        row.key_id, status="retired", retire_after=row.retire_after
                    )

    async def _audit(self, kind: str, actor: str, payload: dict[str, object]) -> None:
        if self._events is None:
            return
        await self._events.append(
            EventEnvelope(
                type=kind,
                event_id=f"{kind}:{uuid.uuid4().hex}",
                stream_scope=f"delegation-custody:{actor}",
                correlation_id=actor,
                source="maistro.workspaces.agent_delegation.custody",
                actor_id=actor,
                payload=payload,
            )
        )


def _reusable(existing: Any, *, now: int, renew: bool) -> tuple[SignedCapabilityLink, ...] | None:
    if existing is None or existing.expires_at <= now:
        return None
    fresh = existing.expires_at - now > CHAIN_TTL_SECONDS - RENEW_AFTER_SECONDS
    if renew and not fresh:
        return None
    return tuple(_link_from(item) for item in json.loads(existing.payload))


def _sign(private: bytes, message: bytes) -> bytes:
    from nacl.signing import SigningKey

    return bytes(SigningKey(private).sign(message).signature)


async def wire_delegation_custody(
    conn: Any,
    *,
    pg_pool: Any = None,
    grant_store: Any,
    workspace_store: Any,
    event_store: Any = None,
    deployment_key: bytes | None = None,
) -> DelegationCustody | None:
    """Wire custody when deployment key material is present.

    Missing material leaves the return value ``None`` so delegated admission
    stays refused. Present but wrong material raises :class:`CustodyError`.
    """
    try:
        key = deployment_key if deployment_key is not None else load_deployment_key()
    except CustodyError:
        logger.exception("delegation custody is configured incorrectly")
        raise
    if key is None:
        logger.error(
            "Delegation stays refused: set %s or %s to a Fernet key kept outside the database.",
            KEY_ENV,
            KEY_FILE_ENV,
        )
        return None
    rows: CustodyBackend
    if pg_pool is not None:
        rows = PostgresCustodyRows(pg_pool)
    elif conn is not None:
        rows = SqliteCustodyRows(conn)
    else:
        logger.warning(
            "No database is available, so delegation keys are in-process and lost on restart."
        )
        rows = MemoryCustodyRows()
    custody = DelegationCustody(
        rows,
        deployment_key=key,
        grant_store=grant_store,
        workspace_store=workspace_store,
        event_store=event_store,
    )
    await custody.ensure_schema()
    return custody


__all__ = [
    "CHAIN_TTL_SECONDS",
    "DEFAULT_ON_ENV",
    "KEY_ENV",
    "KEY_FILE_ENV",
    "RENEW_AFTER_SECONDS",
    "CustodyError",
    "DelegationCustody",
    "PublicKeyView",
    "default_on_enabled",
    "load_deployment_key",
    "wire_delegation_custody",
]
