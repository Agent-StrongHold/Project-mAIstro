"""The canonical User store (`maistro.users`).

The human principal every per-person fact hangs off of. One :class:`UserStore`
protocol with an in-memory reference and SQLite and PostgreSQL twins, selected
by :func:`wire_user_store` on the deployment's existing database. The local
password credential lives on the record and is verified equal-cost through
:meth:`UserStore.authenticate`.
"""

from maistro.users.model import (
    InvalidCredentials,
    User,
    UserDisabled,
    UserError,
    UsernameTaken,
    UserNotFound,
    UserStatus,
    normalize_username,
)
from maistro.users.store import InMemoryUserStore, UserStore

__all__ = [
    "InMemoryUserStore",
    "InvalidCredentials",
    "User",
    "UserDisabled",
    "UserError",
    "UserNotFound",
    "UserStatus",
    "UserStore",
    "UsernameTaken",
    "normalize_username",
]
