"""Redact database-URL credentials before an error path interpolates them.

`maistro.config.database` and `maistro.container` both format startup errors
that name the `database_url` an operator mistyped, and those errors land in
uncaught tracebacks -- process logs and whatever collects them. The redactor
lives here, below both callers, so the configuration module can format its
errors without importing the container: `require_database_url` used to reach
for `maistro.container._redact_url` inside the function, the one lazy import
the configuration package still made back up into the DI container (#3137),
so every deployment whose `DATABASE_URL` was not a PostgreSQL URL paid the
container's entire import cone to print one error message.

Stdlib-only, on purpose. `maistro.config.database` is imported by
`alembic/env.py` on a path where an import failure is reported as a migration
error rather than a config one, and a shared helper must not couple either
consumer to the other's dependency cone.
"""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit


def redact_url(database_url: str) -> str:
    """Drop userinfo from a URL before it goes anywhere it might be read.

    A rejected `database_url` lands in an uncaught startup `ConfigError`, which
    means process logs and whatever collects them. PostgreSQL URLs carry
    `user:password@` as a matter of course, so interpolating the raw value put
    credentials in the logs of every deployment that hit this error — while
    fixing a different silent-failure bug.

    Scheme, host, port and path survive, because those are what makes the error
    diagnosable. An unparseable value is reported as its scheme alone rather than
    echoed: a string urlsplit cannot read is a string this cannot promise to
    redact.
    """
    try:
        parts = urlsplit(database_url)
    except ValueError:
        return f"{database_url.split(':', 1)[0]}:<unparseable>"
    if not parts.netloc:
        return database_url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    userinfo = "***:***@" if (parts.username or parts.password) else ""
    return urlunsplit((parts.scheme, f"{userinfo}{host}", parts.path, "", ""))
