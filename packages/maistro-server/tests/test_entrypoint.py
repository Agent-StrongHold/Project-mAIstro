from __future__ import annotations

import runpy
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from maistro_server import entrypoint as entrypoint_mod
from maistro_server.entrypoint import _psycopg_dsn, _wait_for_migration_lock, run_migrations


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("postgresql://u:p@db/name", "postgresql://u:p@db/name"),
        ("postgres://u:p@db/name", "postgresql://u:p@db/name"),
        ("postgresql+asyncpg://u:p@db/name", "postgresql://u:p@db/name"),
        ("postgresql+psycopg://u:p@db/name", "postgresql://u:p@db/name"),
    ],
)
def test_psycopg_dsn_normalizes_supported_postgres_schemes(source: str, expected: str) -> None:
    assert _psycopg_dsn(source) == expected


def test_migration_lock_retries_until_acquired() -> None:
    connection = Mock()
    connection.execute.return_value.fetchone.side_effect = [(False,), (True,)]

    with patch("maistro_server.entrypoint.time.sleep"):
        _wait_for_migration_lock(connection, timeout_s=1)

    assert connection.execute.call_count == 2


def test_migration_lock_times_out() -> None:
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = (False,)

    with (
        patch("maistro_server.entrypoint.time.monotonic", side_effect=[0.0, 2.0]),
        pytest.raises(TimeoutError, match="migration lock"),
    ):
        _wait_for_migration_lock(connection, timeout_s=1, poll_s=0)


def test_run_migrations_holds_lock_until_upgrade_finishes(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = Mock()
    connection.execute.return_value.fetchone.return_value = (True,)
    context = Mock()
    context.__enter__ = Mock(return_value=connection)
    context.__exit__ = Mock(return_value=False)

    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/name")
    with (
        patch("maistro_server.entrypoint.psycopg.connect", return_value=context) as connect,
        patch("maistro_server.entrypoint.command.upgrade") as upgrade,
    ):
        run_migrations()

    connect.assert_called_once_with("postgresql://u:p@db/name", autocommit=True)
    upgrade.assert_called_once()
    assert "pg_advisory_unlock" in connection.execute.call_args_list[-1].args[0]


def test_entrypoint_mutation_contracts() -> None:
    # L33: _wait_for_migration_lock requires keyword-only timeout_s
    # Use a real returning mock so positional acceptance (under *, -> /,) succeeds instead of raising TypeError on row[0].
    ok_conn = Mock()
    ok_conn.execute.return_value.fetchone.return_value = (True,)
    with pytest.raises(TypeError):
        _wait_for_migration_lock(ok_conn, 1.0)  # type: ignore[misc]

    # L16 (_MIGRATION_LOCK_ID exact), L35 (default poll_s=0.25),
    # L42 (row[0] is True: rejects (False, True) and rejects (1,) truthy int!)
    connection = Mock()
    connection.execute.return_value.fetchone.side_effect = [
        (False, True),
        (1,),
        (True, False),
    ]
    sleeps: list[float] = []
    with patch("maistro_server.entrypoint.time.sleep", side_effect=sleeps.append):
        _wait_for_migration_lock(connection, timeout_s=10.0)

    assert connection.execute.call_count == 3
    assert connection.execute.call_args_list[0].args == (
        "SELECT pg_try_advisory_lock(%s)",
        (0x4D41495354524F,),
    )
    assert sleeps == [0.25, 0.25]

    # L44 (time.monotonic() >= deadline): exact equality monotonic == deadline must time out
    conn_eq = Mock()
    conn_eq.execute.return_value.fetchone.return_value = (False,)
    with (
        patch("maistro_server.entrypoint.time.monotonic", side_effect=[10.0, 11.0]),
        pytest.raises(TimeoutError, match="migration lock"),
    ):
        _wait_for_migration_lock(conn_eq, timeout_s=1.0, poll_s=0)

    # L86 (if __name__ == "__main__": main() — kills Eq_Lt where "__main__" < "__main__" is False)
    exec_calls: list[tuple[str, list[str]]] = []
    cm = Mock()
    cm.__enter__ = Mock(return_value=ok_conn)
    cm.__exit__ = Mock(return_value=False)
    with (
        patch(
            "maistro.config.database.resolve_migration_target_url",
            return_value="postgresql://u:p@db/name",
        ),
        patch("psycopg.connect", return_value=cm),
        patch("alembic.command.upgrade"),
        patch("os.execvp", side_effect=lambda exe, argv: exec_calls.append((exe, argv))),
    ):
        runpy.run_path(str(Path(entrypoint_mod.__file__)), run_name="__main__")
    assert len(exec_calls) == 1
