"""SPEC-010: SQLite Singleton Writer — the invariant that protects state.

These tests define the contract for the state module that all subsystems
must route writes through. All tests should FAIL until the state module
is implemented.
"""

from __future__ import annotations

import contextlib
import inspect
import queue
import shutil
import sqlite3
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from maistro import state as state_mod
from maistro.state import PersistedStore, State, _claim_has_owner


def _has_age() -> bool:
    return shutil.which("age") is not None and shutil.which("age-keygen") is not None


age_required = pytest.mark.skipif(not _has_age(), reason="age not installed")


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "state.db"


class TestSingletonWriter:
    """AC: Exactly one SQLite write-mode connection across conductor lifetime."""

    def test_open_writer_returns_connection(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        conn = state.open_writer()
        assert conn is not None
        conn.execute("CREATE TABLE test (id INTEGER)")
        conn.commit()
        state.close()

    def test_open_writer_raises_on_second_call(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        state.open_writer()
        with pytest.raises(RuntimeError, match=r"open_writer.*once"):
            state.open_writer()
        state.close()

    def test_open_reader_returns_read_only_connection(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        writer = state.open_writer()
        writer.execute("CREATE TABLE test (id INTEGER)")
        writer.commit()

        reader = state.open_reader()
        assert reader.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            reader.execute("INSERT INTO test VALUES (1)")
        state.close()


class TestSubmitQueue:
    """AC: All subsystem writes route through state.submit(transaction)."""

    def test_submit_executes_transaction(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        w = state.open_writer()
        w.execute("CREATE TABLE kv (k TEXT PRIMARY KEY, v TEXT)")
        w.commit()

        state.submit(lambda conn: conn.execute("INSERT INTO kv VALUES (?, ?)", ("hello", "world")))
        state.flush()

        row = w.execute("SELECT v FROM kv WHERE k = 'hello'").fetchone()
        assert row is not None
        assert row[0] == "world"
        state.close()

    def test_submit_is_threadsafe(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        w = state.open_writer()
        w.execute("CREATE TABLE counter (id INTEGER PRIMARY KEY, n INTEGER)")
        w.execute("INSERT INTO counter VALUES (1, 0)")
        w.commit()

        def increment(conn: Any) -> None:
            conn.execute("UPDATE counter SET n = n + 1 WHERE id = 1")

        threads = [threading.Thread(target=lambda: state.submit(increment)) for _ in range(50)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        state.flush()

        row = w.execute("SELECT n FROM counter WHERE id = 1").fetchone()
        assert row[0] == 50
        state.close()

    def test_submit_queue_is_bounded(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path), max_queue_depth=5)
        state.open_writer()

        barrier = threading.Event()

        def blocking_txn(conn: Any) -> None:
            barrier.wait()

        for _ in range(5):
            state.submit(blocking_txn)

        with pytest.raises(Exception, match=r"backpressure|queue.*full"):
            state.submit(blocking_txn)

        barrier.set()
        state.close()


class TestWALAndCheckpoint:
    """AC: WAL checkpoint runs periodically; DB does not grow unboundedly."""

    def test_wal_mode_enabled(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        state.open_writer()

        row = state.open_reader().execute("PRAGMA journal_mode").fetchone()
        assert row[0].lower() == "wal"
        state.close()

    def test_checkpoint_reduces_wal_size(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        w = state.open_writer()
        w.execute("CREATE TABLE big (id INTEGER PRIMARY KEY, data TEXT)")
        w.commit()

        for i in range(1000):
            state.submit(
                lambda conn, i=i: conn.execute(
                    "INSERT INTO big (data) VALUES (?)", (f"data-{i}" * 10,)
                )
            )
        state.flush()

        wal_path = db_path.with_suffix(".db-wal")
        wal_before = wal_path.stat().st_size if wal_path.exists() else 0

        state.checkpoint()

        wal_after = wal_path.stat().st_size if wal_path.exists() else 0
        assert wal_after <= wal_before
        state.close()


@age_required
class TestEncryptedBackups:
    """AC: State DB backups are encrypted with admin keypair before writing to disk."""

    def test_backup_file_is_age_encrypted(self, db_path: Path, tmp_path: Path) -> None:
        import subprocess

        from maistro.state import State

        if not _has_age():
            pytest.skip("age and age-keygen are required for encrypted backup tests")

        state = State(db_path=str(db_path))
        w = state.open_writer()
        w.execute("CREATE TABLE test (id INTEGER)")
        w.execute("INSERT INTO test VALUES (42)")
        w.commit()

        result = subprocess.run(["age-keygen"], capture_output=True, text=True, check=True)
        secret_key = result.stdout.strip()
        public_key = secret_key.split("# public key: ")[1].split("\n")[0]

        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()

        state.backup(
            backup_dir=str(backup_dir),
            admin_public_key=public_key,
        )

        backups = list(backup_dir.glob("*.db.age"))
        assert len(backups) == 1

        raw = backups[0].read_bytes()
        assert raw.startswith(b"age-encryption.org/v1\n")

        key_file = backup_dir / "test.key"
        key_file.write_text(secret_key)

        decrypted = subprocess.run(
            ["age", "-d", "-i", str(key_file), "-o", str(backup_dir / "decrypted.db")],
            input=backups[0].read_bytes(),
            capture_output=True,
        )
        assert decrypted.returncode == 0
        assert (backup_dir / "decrypted.db").exists()
        state.close()

    def test_no_plaintext_backup_written(self, db_path: Path, tmp_path: Path) -> None:
        import subprocess

        from maistro.state import State

        if not _has_age():
            pytest.skip("age and age-keygen are required for encrypted backup tests")

        state = State(db_path=str(db_path))
        state.open_writer()

        result = subprocess.run(["age-keygen"], capture_output=True, text=True, check=True)
        secret_key = result.stdout.strip()
        public_key = secret_key.split("# public key: ")[1].split("\n")[0]

        backup_dir = tmp_path / "backups"
        backup_dir.mkdir()

        state.backup(
            backup_dir=str(backup_dir),
            admin_public_key=public_key,
        )

        assert not list(backup_dir.glob("*.db"))
        assert not list(backup_dir.glob("*.db.bak"))
        state.close()


class TestMigrations:
    """AC: Schema migrations run atomically at startup; failed migration rolls back completely."""

    def test_migration_applies_cleanly(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        state.open_writer()

        tables = (
            state.open_reader()
            .execute("SELECT name FROM sqlite_master WHERE type='table'")
            .fetchall()
        )
        table_names = [t[0] for t in tables]
        assert "schema_migrations" in table_names
        state.close()

    def test_failed_migration_rolls_back(self, db_path: Path) -> None:
        from maistro.state import MigrationFailedError, State

        state = State(db_path=str(db_path))

        with pytest.raises(MigrationFailedError, match="MIGRATION_FAILED"):
            state.run_migration(
                "broken_001",
                up="CREATE TABLE good (id INTEGER); THIS IS BAD SQL;",
            )

        tables = (
            state.open_reader()
            .execute("SELECT name FROM sqlite_master WHERE type='table'")
            .fetchall()
        )
        table_names = [t[0] for t in tables]
        assert "good" not in table_names
        state.close()


class TestConcurrentReads:
    """AC: Concurrent reads work without contention while writer is active."""

    def test_many_concurrent_readers(self, db_path: Path) -> None:
        from maistro.state import State

        state = State(db_path=str(db_path))
        w = state.open_writer()
        w.execute("CREATE TABLE kv (k TEXT, v TEXT)")
        for i in range(100):
            w.execute("INSERT INTO kv VALUES (?, ?)", (f"k{i}", f"v{i}"))
        w.commit()

        results: list[str] = []
        errors: list[Exception] = []

        def reader_fn(idx: int) -> None:
            try:
                r = state.open_reader()
                row = r.execute("SELECT v FROM kv WHERE k = ?", (f"k{idx}",)).fetchone()
                results.append(row[0])
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=reader_fn, args=(i,)) for i in range(100)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        assert len(results) == 100
        assert sorted(results) == sorted(f"v{i}" for i in range(100))
        state.close()


class _ItemModel(BaseModel):
    username: str
    label: str = "x"


class TestStateMutationContracts:
    """Comprehensive mutation contracts for State and PersistedStore."""

    def test_claim_has_owner_all_branches(self, db_path: Path) -> None:
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            "CREATE TABLE kv_store (store_name TEXT, key TEXT, value TEXT, updated_at TEXT)"
        )
        conn.execute("INSERT INTO kv_store VALUES ('s', 'bad_json', '{bad', 't')")
        conn.execute("INSERT INTO kv_store VALUES ('s', 'null_val', NULL, 't')")
        conn.execute("INSERT INTO kv_store VALUES ('s', 'list_val', '[1, 2]', 't')")
        conn.execute("INSERT INTO kv_store VALUES ('s', 'ok', '{\"user_id\": \"u_mid\"}', 't')")
        conn.commit()
        try:
            assert _claim_has_owner(conn, "s", "missing", "u_mid") is False
            assert _claim_has_owner(conn, "s", "bad_json", "u_mid") is False
            assert _claim_has_owner(conn, "s", "null_val", "u_mid") is False
            assert _claim_has_owner(conn, "s", "list_val", "u_mid") is False
            assert _claim_has_owner(conn, "s", "ok", "u_aaa") is False
            assert _claim_has_owner(conn, "s", "ok", "u_zzz") is False
            fresh = "u_mid".encode("ascii").decode("ascii")
            assert _claim_has_owner(conn, "s", "ok", fresh) is True
        finally:
            conn.close()

    def test_retry_on_locked_backoff_and_boundaries(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sig = inspect.signature(State._retry_on_locked)
        assert sig.parameters["attempts"].kind is inspect.Parameter.KEYWORD_ONLY
        assert sig.parameters["attempts"].default == 5

        sleeps: list[float] = []
        uniform_args: list[tuple[float, float]] = []
        monkeypatch.setattr(state_mod.time, "sleep", sleeps.append)

        def fake_uniform(a: float, b: float) -> float:
            uniform_args.append((a, b))
            return 0.0123

        monkeypatch.setattr(state_mod.random, "uniform", fake_uniform)

        # Exhausts default 5 attempts -> sleeps 4 times with exact backoff formula
        calls = 0

        def always_locked() -> None:
            nonlocal calls
            calls += 1
            raise sqlite3.OperationalError("DATABASE IS LOCKED")

        with pytest.raises(sqlite3.OperationalError, match="DATABASE IS LOCKED"):
            State._retry_on_locked(always_locked)
        assert calls == 5
        assert uniform_args == [(0, 0.05)] * 4
        assert sleeps == [
            pytest.approx(0.05 * 1 + 0.0123),
            pytest.approx(0.05 * 2 + 0.0123),
            pytest.approx(0.05 * 3 + 0.0123),
            pytest.approx(0.05 * 4 + 0.0123),
        ]

        # Non-locked OperationalError raises immediately with zero sleeps
        sleeps.clear()
        non_lock_calls = 0

        def syntax_err() -> None:
            nonlocal non_lock_calls
            non_lock_calls += 1
            raise sqlite3.OperationalError("near bad: syntax error")

        with pytest.raises(sqlite3.OperationalError, match="syntax error"):
            State._retry_on_locked(syntax_err)
        assert non_lock_calls == 1
        assert sleeps == []

        # Succeeds after 1 retry
        attempt_n = 0

        def flaky() -> None:
            nonlocal attempt_n
            attempt_n += 1
            if attempt_n == 1:
                raise sqlite3.OperationalError("database is locked")

        State._retry_on_locked(flaky, attempts=3)
        assert attempt_n == 2
        assert len(sleeps) == 1

    def test_state_defaults_reader_cross_thread_checkpoint_sync_and_backup(
        self, db_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Signatures & default values
        assert inspect.signature(State.__init__).parameters["max_queue_depth"].default == 10000
        sig_ss = inspect.signature(State.submit_sync)
        assert sig_ss.parameters["timeout"].kind is inspect.Parameter.KEYWORD_ONLY
        assert sig_ss.parameters["timeout"].default == 30.0
        assert inspect.signature(State.flush).parameters["timeout"].default == 30.0
        assert inspect.signature(State.close).parameters["timeout"].default == 5.0

        state = State(db_path=db_path)
        assert state._max_queue_depth == 10000
        # checkpoint before open_writer is a safe no-op
        state.checkpoint()

        state.open_writer()
        assert state._writer_thread is not None and state._writer_thread.daemon is True

        # Reader opened on main thread works from worker thread (check_same_thread=False)
        reader = state.open_reader()
        cross_ok: list[int] = []

        def use_reader() -> None:
            cross_ok.append(reader.execute("SELECT 1").fetchone()[0])

        t = threading.Thread(target=use_reader)
        t.start()
        t.join()
        reader.close()
        assert cross_ok == [1]

        # checkpoint passes timeout=10.0 to Event.wait
        wait_timeouts: list[float | None] = []
        orig_wait = threading.Event.wait

        def spy_wait(self: threading.Event, timeout: float | None = None) -> bool:
            wait_timeouts.append(timeout)
            return orig_wait(self, timeout=timeout)

        monkeypatch.setattr(threading.Event, "wait", spy_wait)
        state.checkpoint()
        assert 10.0 in wait_timeouts
        monkeypatch.setattr(threading.Event, "wait", orig_wait)

        # submit_sync timeout and error propagation
        gate = threading.Event()

        def blocker(_conn: sqlite3.Connection) -> None:
            gate.wait(timeout=2.0)

        state.submit(blocker)
        with pytest.raises(TimeoutError, match=r"0\.0s"):
            state.submit_sync(lambda _c: None, timeout=0.01)
        gate.set()
        state.flush()

        def boom(_conn: sqlite3.Connection) -> None:
            raise ValueError("write boom")

        with pytest.raises(ValueError, match="write boom"):
            state.submit_sync(boom)

        # backup: nested dir creation, subprocess args, CalledProcessError invalid UTF-8, missing_ok cleanup
        nested_dir = tmp_path / "a" / "b" / "backups"
        seen_kwargs: list[dict[str, Any]] = []

        def fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
            seen_kwargs.append({"cmd": cmd, **kwargs})
            # Also delete tmp_plain to verify unlink(missing_ok=True)
            for p in nested_dir.glob("*.tmp"):
                p.unlink()
            return subprocess.CompletedProcess(cmd, 0, b"", b"")

        monkeypatch.setattr(state_mod.subprocess, "run", fake_run)
        state.backup(nested_dir, "age1pubkey")
        assert nested_dir.is_dir()
        assert seen_kwargs[0]["capture_output"] is True
        assert seen_kwargs[0]["check"] is True
        assert isinstance(seen_kwargs[0]["input"], bytes) and len(seen_kwargs[0]["input"]) > 0

        def fail_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.CalledProcessError(1, cmd, stderr=b"\xffbad-utf8")

        monkeypatch.setattr(state_mod.subprocess, "run", fail_run)
        with pytest.raises(RuntimeError, match=r"Failed to encrypt backup: .*bad-utf8"):
            state.backup(nested_dir, "age1pubkey")
        assert list(nested_dir.glob("*.tmp")) == []

        state.close()

    def test_close_degraded_paths_and_writer_loop_timeout(
        self, db_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level("ERROR", logger="maistro.state")

        # close() before open_writer() sets _shutdown
        unopened = State(db_path=db_path)
        unopened.close()
        assert unopened._shutdown.is_set() is True

        # close() with full queue + un-joined thread + held writer_lock logs all degraded paths
        s = State(db_path=db_path, max_queue_depth=1)
        s.open_writer()
        # Hold writer_lock so writer thread cannot pull from queue or finish
        s._writer_lock.acquire()
        try:
            # Fill queue (1 item running or waiting, 1 item filling queue)
            s._tx_queue.put_nowait(state_mod._Tx(lambda _c: None))
            with contextlib.suppress(queue.Full):
                s._tx_queue.put_nowait(state_mod._Tx(lambda _c: None))
            s.close(timeout=0.02)
            assert "cannot drain" in caplog.text or "drain timed out" in caplog.text
            assert "did not exit" in caplog.text
            assert "could not acquire the writer lock" in caplog.text
            assert s._writer is not None
        finally:
            s._writer_lock.release()
            # Clean up leaked writer thread & connection
            if s._writer is not None:
                s._writer.close()
                s._writer = None

        # close() drain timeout specifically (queue NOT full, drain never completes)
        caplog.clear()
        s2 = State(db_path=db_path, max_queue_depth=10)
        s2.open_writer()
        hold = threading.Event()
        started = threading.Event()

        def stall(_conn: sqlite3.Connection) -> None:
            started.set()
            hold.wait(timeout=2.0)

        s2.submit(stall)
        assert started.wait(timeout=1.0)
        s2.close(timeout=0.02)
        assert "drain timed out" in caplog.text
        hold.set()
        if s2._writer is not None:
            with s2._writer_lock:
                s2._writer.close()
                s2._writer = None

        # _writer_loop passes timeout=0.1 to queue.get
        s3 = State(db_path=db_path)
        get_timeouts: list[float | None] = []
        orig_get = s3._tx_queue.get

        def spy_get(block: bool = True, timeout: float | None = None) -> Any:
            get_timeouts.append(timeout)
            return orig_get(block=block, timeout=timeout)

        monkeypatch.setattr(s3._tx_queue, "get", spy_get)
        s3.open_writer()
        s3.flush()
        s3.close()
        assert 0.1 in get_timeouts

    def test_persisted_store_initialize_warnings_and_all_unique_atomic_contracts(
        self, db_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # Keyword-only timeout=30.0 on all 5 unique/atomic PersistedStore methods
        for name in (
            "put_model_unique",
            "put_model_if_unique",
            "put_raw_if_absent",
            "put_raw_with_unique_claims",
            "delete_raw_with_unique_claims",
        ):
            sig = inspect.signature(getattr(PersistedStore, name))
            assert sig.parameters["timeout"].kind is inspect.Parameter.KEYWORD_ONLY
            assert sig.parameters["timeout"].default == 30.0

        # Pre-seed duplicate usernames in kv_store before initialize() so both
        # _warn_about_unclaimed_duplicate_usernames and _enforce_username_uniqueness_at_db_boundary trigger
        raw_conn = sqlite3.connect(str(db_path))
        raw_conn.execute(
            "CREATE TABLE kv_store (store_name TEXT NOT NULL, key TEXT NOT NULL, "
            "value TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY (store_name, key))"
        )
        raw_conn.execute(
            "INSERT INTO kv_store VALUES ('users', 'u1', '{\"username\":\"Alice\"}', 't')"
        )
        raw_conn.execute(
            "INSERT INTO kv_store VALUES ('users', 'u2', '{\"username\":\"alice\"}', 't')"
        )
        raw_conn.commit()
        raw_conn.close()

        caplog.set_level("WARNING", logger="maistro.state")
        state = State(db_path=db_path)
        store = PersistedStore(state)
        store.initialize()  # opens writer itself
        assert "1 'users' record(s) hold a duplicate username" in caplog.text
        assert "u2" in caplog.text
        assert "could not create the database-level username-uniqueness index" in caplog.text
        # Calling initialize() again when writer is ALREADY open must not call open_writer() twice
        store.initialize()

        # Basic get/contains/list_all/get_raw/list_all_raw
        assert store.get("items", "missing", _ItemModel) is None
        assert store.contains("items", "missing") is False
        assert store.get_raw("items", "missing") is None
        store.put("items", "k1", _ItemModel(username="bob", label="v1"))
        assert store.contains("items", "k1") is True
        got = store.get("items", "k1", _ItemModel)
        assert got is not None and got.username == "bob"
        assert [m.username for m in store.list_all("items", _ItemModel)] == ["bob"]
        assert store.get_raw("items", "k1") is not None
        assert store.list_all_raw("items")[0][0] == "k1"

        # put_model_unique: insert, update same key (non-interned), collide with key < and key >
        assert (
            store.put_model_unique("u", "k_mid", _ItemModel(username="Sam"), ("username",)) is True
        )
        fresh_mid = "k_mid".encode("ascii").decode("ascii")
        assert (
            store.put_model_unique(
                "u", fresh_mid, _ItemModel(username="sam", label="v2"), ("username",)
            )
            is True
        )
        assert (
            store.put_model_unique("u", "k_aaa", _ItemModel(username="SAM"), ("username",)) is False
        )
        assert (
            store.put_model_unique("u", "k_zzz", _ItemModel(username="SAM"), ("username",)) is False
        )

        # put_model_if_unique: first succeeds, second fails
        assert store.put_model_if_unique("u2", "a1", _ItemModel(username="Zed"), "username") is True
        assert (
            store.put_model_if_unique("u2", "a2", _ItemModel(username="zed"), "username") is False
        )

        # put_raw_if_absent: first succeeds, second fails
        assert store.put_raw_if_absent("raw", "r1", '{"a":1}') is True
        assert store.put_raw_if_absent("raw", "r1", '{"a":2}') is False

        # put_raw_with_unique_claims & delete_raw_with_unique_claims validation + 2 claims + 1 record
        with pytest.raises(ValueError, match="claims and records"):
            store.put_raw_with_unique_claims([], [("rec", "k", "{}")])
        with pytest.raises(ValueError, match="claims and records"):
            store.put_raw_with_unique_claims([("cl", "k", "{}")], [])
        with pytest.raises(ValueError, match="claims and records"):
            store.delete_raw_with_unique_claims([], [("rec", "k")])
        with pytest.raises(ValueError, match="claims and records"):
            store.delete_raw_with_unique_claims([("cl", "k", "u1")], [])

        claims = [
            ("claims", "c1", '{"user_id":"uid1"}'),
            ("claims", "c2", '{"user_id":"uid1"}'),
        ]
        records = [("recs", "uid1", '{"name":"one"}')]
        assert store.put_raw_with_unique_claims(claims, records) is True
        # Duplicate claim fails & rolls back
        assert store.put_raw_with_unique_claims(claims, [("recs", "uid2", "{}")]) is False
        assert store.get_raw("recs", "uid2") is None

        # delete_raw_with_unique_claims: wrong owner -> False; missing record -> False + rolls back claims!
        assert (
            store.delete_raw_with_unique_claims(
                [("claims", "c1", "wrong"), ("claims", "c2", "uid1")],
                [("recs", "uid1")],
            )
            is False
        )
        assert (
            store.delete_raw_with_unique_claims(
                [("claims", "c1", "uid1"), ("claims", "c2", "uid1")],
                [("recs", "uid1"), ("recs", "nonexistent")],
            )
            is False
        )
        assert store.get_raw("claims", "c1") is not None
        assert store.get_raw("recs", "uid1") is not None

        # Exact 2 claims + 1 record (len(claims) != len(records)) -> deletes all and returns True
        assert (
            store.delete_raw_with_unique_claims(
                [("claims", "c1", "uid1"), ("claims", "c2", "uid1")],
                [("recs", "uid1")],
            )
            is True
        )
        assert store.get_raw("claims", "c1") is None
        assert store.get_raw("recs", "uid1") is None

        # Timeout paths on all 5 methods (submit no-op)
        orig_submit = state.submit
        monkeypatch.setattr(state, "submit", lambda _fn: None)
        with pytest.raises(TimeoutError):
            store.put_model_unique(
                "u", "t1", _ItemModel(username="t1"), ("username",), timeout=0.005
            )
        with pytest.raises(TimeoutError):
            store.put_model_if_unique(
                "u", "t2", _ItemModel(username="t2"), "username", timeout=0.005
            )
        with pytest.raises(TimeoutError):
            store.put_raw_if_absent("u", "t3", "{}", timeout=0.005)
        with pytest.raises(TimeoutError):
            store.put_raw_with_unique_claims([("c", "k", "{}")], [("r", "k", "{}")], timeout=0.005)
        with pytest.raises(TimeoutError):
            store.delete_raw_with_unique_claims([("c", "k", "u")], [("r", "k")], timeout=0.005)

        # Error + rollback + __cause__ paths on all 5 methods (passing broken connection)
        class _BrokenConn:
            def __init__(self) -> None:
                self.rolled_back = False

            def execute(self, *_a: Any, **_kw: Any) -> Any:
                raise sqlite3.OperationalError("forced failure")

            def executemany(self, *_a: Any, **_kw: Any) -> Any:
                raise sqlite3.OperationalError("forced failure")

            def rollback(self) -> None:
                self.rolled_back = True

        def submit_broken(fn: Any) -> None:
            fn(_BrokenConn())

        monkeypatch.setattr(state, "submit", submit_broken)
        for call in (
            lambda: store.put_model_unique("u", "e1", _ItemModel(username="e1"), ("username",)),
            lambda: store.put_model_if_unique("u", "e2", _ItemModel(username="e2"), "username"),
            lambda: store.put_raw_if_absent("u", "e3", "{}"),
            lambda: store.put_raw_with_unique_claims([("c", "k", "{}")], [("r", "k", "{}")]),
            lambda: store.delete_raw_with_unique_claims([("c", "k", "u")], [("r", "k")]),
        ):
            with pytest.raises(RuntimeError) as ei:
                call()
            assert isinstance(ei.value.__cause__, sqlite3.OperationalError)

        monkeypatch.setattr(state, "submit", orig_submit)
        state.close()

    def test_state_final_10_mutation_kills(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # 1. L109 Sub_BitXor: even attempts=2 -> 2-1=1 raises on attempt 1, whereas 2^1=3 swallows exception!
        monkeypatch.setattr(state_mod.time, "sleep", lambda _s: None)
        calls = 0

        def always_locked() -> None:
            nonlocal calls
            calls += 1
            raise sqlite3.OperationalError("database is locked")

        with pytest.raises(sqlite3.OperationalError):
            State._retry_on_locked(always_locked, attempts=2)
        assert calls == 2

        # 2. L387 ReplaceContinueWithBreak: writer loop MUST survive queue.Empty (>0.1s idle) and still commit!
        s_idle = State(tmp_path / "idle.db")
        s_idle.open_writer()
        # Wait > 0.1s for at least one queue.Empty timeout in _writer_loop
        wait_ev = threading.Event()
        wait_ev.wait(timeout=0.18)
        done = threading.Event()
        ran: list[bool] = []

        def mark_ran(conn: sqlite3.Connection) -> None:
            conn.execute("CREATE TABLE IF NOT EXISTS t_idle (x INT)")
            ran.append(True)
            done.set()

        s_idle.submit(mark_ran)
        assert done.wait(timeout=2.0) is True
        assert ran == [True]

        # 3. L334 (_writer_open=False) and L368 (close closes _writer and sets _writer = None)
        s_idle.close()
        assert s_idle._writer_open is False
        assert s_idle._writer is None
        with pytest.raises(RuntimeError):
            s_idle.submit(lambda _c: None)

        # 4. L340 except queue.Full: close() on a full queue logs error and does not raise queue.Full
        s_full = State(tmp_path / "full.db")
        s_full.open_writer()

        def raise_full(*_a: Any, **_kw: Any) -> None:
            raise queue.Full

        monkeypatch.setattr(s_full._tx_queue, "put", raise_full)
        caplog.clear()
        with caplog.at_level("ERROR"):
            s_full.close(timeout=0.05)
        assert "queue full" in caplog.text

        # 5. L907 (Add_BitOr, Add_BitXor, Sub_Mod) and L947 (row[1] -> row[0])
        # Fresh State DB so before == 2 (exact 1 claim + 1 record), then delete 1 claim + 1 record (k=2):
        # 1+1=2 vs 1|1=1 vs 1^1=0; total_changes=4 -> 4-2=2 vs 4%2=0!
        s_del = State(tmp_path / "del.db")
        store = PersistedStore(s_del)
        store.initialize()
        assert (
            store.put_raw_with_unique_claims(
                [("claims", "ck1", '{"user_id":"u1"}')],
                [("recs", "rk1", "val-distinct")],
            )
            is True
        )
        # Verify list_all_raw returns (key, value) not (key, key) -> kills L947
        assert store.list_all_raw("recs") == [("rk1", "val-distinct")]
        assert (
            store.delete_raw_with_unique_claims(
                [("claims", "ck1", "u1")],
                [("recs", "rk1")],
            )
            is True
        )
        assert store.get_raw("claims", "ck1") is None
        assert store.get_raw("recs", "rk1") is None
        # Second fresh State connection has conn.total_changes == 0 before delete -> kills L907 Sub_Mod (% 0 -> ZeroDivisionError)!
        assert (
            store.put_raw_with_unique_claims(
                [("claims", "ck2", '{"user_id":"u2"}')],
                [("recs", "rk2", "v2")],
            )
            is True
        )
        s_del.close()
        s_del2 = State(tmp_path / "del.db")
        s_del2.open_writer()
        store2 = PersistedStore(s_del2)
        assert (
            store2.delete_raw_with_unique_claims(
                [("claims", "ck2", "u2")],
                [("recs", "rk2")],
            )
            is True
        )
        s_del2.close()
