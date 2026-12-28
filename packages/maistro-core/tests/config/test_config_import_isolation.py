"""Importing the configuration must not import the container (#3137).

`require_database_url` formatted its "not a PostgreSQL URL" refusal by lazily
importing `_redact_url` from `maistro.container`. The laziness kept the cycle
from going eager at import time, but the dependency direction stayed wrong:
the configuration module reached back up into the DI container that wires it,
so every deployment whose `DATABASE_URL` was not a PostgreSQL URL paid the
container's entire import cone -- agents, memory, graph, the whole wiring --
just to print one error message. The redactor now lives in
`maistro.config.redaction`, below both callers.

Every isolation proof here runs in a child interpreter where
`maistro.container` is *blocked*, not merely observed afterwards: inside this
suite's interpreter the container is already imported by sibling tests, so an
in-process `sys.modules` check proves nothing (the same reasoning that makes
`tests/security/sentinel/test_integrity.py` run its import proofs in a child).
A meta-path hook turns any container import -- through error formatting or
anything else -- into a loud failure naming the back-import, instead of a
silent pass.
"""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

from maistro.config.database import require_database_url
from maistro.config.redaction import redact_url
from maistro.types.errors import ConfigError

#: A password planted in URLs that must be redacted. A realistic value is the
#: point: a sentinel like "x" would survive sloppy redaction by coincidence,
#: and the assertion has to fail against the regression it names.
SENTINEL = "hunter2-sentinel-pw"

#: The database environment these tests own. Every child and in-process case
#: strips these from the ambient environment first, so a developer shell with
#: `DATABASE_URL` set cannot answer for the case under test.
_DATABASE_ENV_NAMES = ("DATABASE_URL", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")

_BLOCK_CONTAINER = (
    "import sys\n"
    "class _Blocked:\n"
    "    def find_spec(self, name, path=None, target=None):\n"
    "        if name == 'maistro.container':\n"
    "            raise ModuleNotFoundError(f'blocked: {name}', name=name)\n"
    "        return None\n"
    "sys.meta_path.insert(0, _Blocked())\n"
)


def _run_child(statement: str, env_overrides: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run `statement` in a child interpreter with `maistro.container` blocked.

    The child inherits this process's environment with the database variables
    replaced, so the resolution under test answers about the environment the
    test set rather than whatever the surrounding shell holds. `REQUIRE_AUTH`
    and `MAISTRO_DRY_RUN` match the collection environment the suite inventory
    records, so the config import chain cannot fail on a missing secret.
    """
    env = {k: v for k, v in os.environ.items() if k not in _DATABASE_ENV_NAMES}
    env.setdefault("REQUIRE_AUTH", "false")
    env.setdefault("MAISTRO_DRY_RUN", "1")
    env.update(env_overrides)
    return subprocess.run(  # fixed argv, no shell
        [sys.executable, "-c", _BLOCK_CONTAINER + statement],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_importing_the_configuration_alone_does_not_import_the_container() -> None:
    """`import maistro.config` in a fresh process, with every import of
    `maistro.container` blocked outright. Before #3137 this passed only
    because the back-import was lazy; the refusal path below still pulled
    the container in."""
    result = _run_child(
        "import maistro.config\n"
        "import maistro.config.database\n"
        "import maistro.config.redaction\n"
        "assert 'maistro.container' not in sys.modules\n"
        "print('IMPORTED')\n",
        {},
    )

    assert result.returncode == 0, result.stderr
    assert "IMPORTED" in result.stdout


def test_the_migration_refusal_formats_its_error_without_the_container() -> None:
    """The regression the lazy import existed for: `require_database_url`
    rejecting a non-PostgreSQL `DATABASE_URL` interpolates the redacted URL
    into the message, and it must do so with `maistro.container` still
    blocked -- through the shared redactor, not by importing the container."""
    statement = (
        "import sys\n"
        "from maistro.config.database import require_database_url\n"
        "from maistro.types.errors import ConfigError\n"
        "try:\n"
        "    require_database_url()\n"
        "except ConfigError as err:\n"
        "    message = str(err)\n"
        "else:\n"
        "    raise SystemExit('require_database_url did not refuse')\n"
        "assert 'leaked-pw' not in message, message\n"
        "assert '***:***@' in message, message\n"
        "assert 'maistro.container' not in sys.modules, 'container imported through error formatting'\n"
        "print('REFUSED-CLEANLY')\n"
    )

    result = _run_child(statement, {"DATABASE_URL": "mysql://root:leaked-pw@db/app"})

    assert result.returncode == 0, result.stderr
    assert "REFUSED-CLEANLY" in result.stdout


@pytest.mark.parametrize(
    ("url", "redacted_form"),
    [
        ("mysql://ops-user:hunter2-sentinel-pw@db/app", "mysql://***:***@db/app"),
        ("redis://:hunter2-sentinel-pw@cache:6379", "redis://***:***@cache:6379"),
        # One slash, not two: urlsplit files the whole credential-bearing tail
        # under *path* and reports an empty netloc, so the redactor hands the
        # input back unchanged -- the input carries no userinfo it could drop.
        ("postgres:/maistro", "postgres:/maistro"),
        # A string urlsplit cannot read is a string redaction cannot promise
        # to sanitize, so it is reported as its scheme alone rather than echoed.
        (
            "mysql://ops-user:hunter2-sentinel-pw@[not-an-ipv6/db",
            "mysql:<unparseable>",
        ),
    ],
)
def test_invalid_urls_refuse_with_the_secret_sentinel_redacted(
    url: str, redacted_form: str, monkeypatch
) -> None:
    """The rejection names the offending URL in a form that keeps the
    sentinel secret out of the traceback it lands in."""
    for name in _DATABASE_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", url)

    with pytest.raises(ConfigError) as caught:
        require_database_url()

    message = str(caught.value)
    assert SENTINEL not in message, message
    assert "ops-user" not in message, message
    assert redacted_form in message, message
    assert "not a PostgreSQL URL" in message, message


@pytest.mark.parametrize(
    ("env_overrides", "expected"),
    [
        pytest.param({}, "", id="empty"),
        pytest.param(
            {"DATABASE_URL": "sqlite:///var/lib/maistro.db"},
            "sqlite:///var/lib/maistro.db",
            id="explicit-sqlite",
        ),
        pytest.param(
            {
                "DB_HOST": "db.internal",
                "DB_PORT": "5433",
                "DB_NAME": "maistro_prod",
                "DB_USER": "maistro",
                "DB_PASSWORD": SENTINEL,
            },
            f"postgresql+psycopg://maistro:{SENTINEL}@db.internal:5433/maistro_prod",
            id="composed-postgresql",
        ),
    ],
)
def test_the_three_resolutions_answer_without_the_container(
    env_overrides: dict[str, str], expected: str
) -> None:
    """Empty, explicit SQLite and composed PostgreSQL -- the three answers
    `resolve_database_url` can give -- each resolve correctly in a fresh
    process with `maistro.container` blocked. The composed case is the one the
    back-import could have broken hardest: `_compose_from_db_env` constructs
    `DatabaseSettings`, and a wrong dependency direction here would surface as
    the container's import cone being pulled (and blocked) mid-resolution."""
    result = _run_child(
        "from maistro.config.database import resolve_database_url\nprint(resolve_database_url())\n",
        env_overrides,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


def test_the_redactor_reported_by_the_refusal_is_the_shared_one(monkeypatch) -> None:
    """`require_database_url` must interpolate exactly what
    `maistro.config.redaction.redact_url` produces -- not a private copy that
    can drift from the container's redaction (the drift #3137 removes)."""
    url = "mysql://ops-user:hunter2-sentinel-pw@db.internal:3306/maistro"
    for name in _DATABASE_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_URL", url)

    with pytest.raises(ConfigError) as caught:
        require_database_url()

    assert redact_url(url) in str(caught.value)
