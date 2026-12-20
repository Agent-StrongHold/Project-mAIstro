"""What a turn identity is, for every store that records one (ADR-083026-5fab).

One rule, in the session domain that owns the concept, rather than three copies
in three stores that could drift apart -- a twin that is merely similar is a
twin nobody can rely on.
"""

from __future__ import annotations


class SessionNotOwned(Exception):
    """A write named a session that already belongs to a different owner.

    Raised by ``append_messages`` when the session was first written under one
    ``owner_id`` and a later append arrives under another. The session is not
    re-bound and nothing is written: a client-supplied session id must never
    become a way to write into someone else's history.
    """

    def __init__(self, session_id: str, owner_id: str) -> None:
        super().__init__(f"session {session_id!r} is owned by another principal")
        self.session_id = session_id
        self.owner_id = owner_id


def resolve_owner_id(owner_id: str | None) -> str:
    """The owner key a store persists and filters on.

    ``None`` and ``""`` both mean "no authenticated principal" and persist as
    ``""`` — one anonymous owner, not two — so an anonymous session is readable
    by the anonymous caller that created it and by nobody with an identity.
    """
    return owner_id or ""


def owner_key(owner_id: str | None, workspace_id: str | None) -> tuple[str, str]:
    """The (owner, workspace) pair every session read and write is bound to.

    Owner decision 2026-12-20: a session belongs to a principal *in a
    Workspace*, so switching Workspaces never leaks a conversation across the
    boundary and the same principal has distinct histories per Workspace. Both
    halves are normalized through :func:`resolve_owner_id` so ``None`` and
    ``""`` are one anonymous value, not two keys that almost match.
    """
    return (resolve_owner_id(owner_id), resolve_owner_id(workspace_id))


def reject_blank_turn_id(turn_id: str | None) -> None:
    """A turn identity is either absent or a name; ``""`` is neither.

    An empty string reads as absent everywhere the codebase uses ``or``, so
    accepting one would mean an append that believes it is protected against a
    retry and is not -- the exact failure this change exists to remove, arrived
    at by a different road.
    """
    if turn_id is not None and not turn_id:
        raise ValueError("turn_id must be a non-empty string, or None")


__all__ = ["SessionNotOwned", "owner_key", "reject_blank_turn_id", "resolve_owner_id"]
