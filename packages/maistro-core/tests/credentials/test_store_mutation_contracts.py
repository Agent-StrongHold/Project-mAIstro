"""Mutation contracts for maistro.credentials.store."""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

import pytest

from maistro.credentials import store as store_mod
from maistro.credentials.store import (
    DEFAULT_CONNECTION_NAME,
    DEFAULT_WORKSPACE_ID,
    CredentialStoreUnavailable,
    MasterKeyRotationResult,
    UserCredentialStore,
    _atomic_write_bytes,
    _bucket_key,
    _fsync_dir,
    _key_reads_store,
    generate_master_key,
    repair_interrupted_rotation,
)


class TestCredentialStoreMutationContracts:
    def test_keyword_only_signatures_frozen_result_and_bucket_key_boundaries(
        self, tmp_path: Path
    ) -> None:
        # Keyword-only contracts across all 9 public/private entry points
        for fn, param in (
            (_atomic_write_bytes, "mode"),
            (repair_interrupted_rotation, "master_key_dir"),
            (UserCredentialStore.__init__, "master_key"),
            (UserCredentialStore.open, "master_key_dir"),
            (UserCredentialStore.list_providers_for_user, "workspace_id"),
            (UserCredentialStore.set_secret, "workspace_id"),
            (UserCredentialStore.delete_secret, "workspace_id"),
            (UserCredentialStore.has_secret, "workspace_id"),
            (UserCredentialStore.use_secret, "workspace_id"),
        ):
            assert inspect.signature(fn).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY

        # Frozen MasterKeyRotationResult
        res = MasterKeyRotationResult(
            users=1,
            secrets=2,
            key_path=tmp_path / "k",
            store_path=tmp_path / "s",
            env_var_active=False,
        )
        with pytest.raises(FrozenInstanceError):
            res.users = 99  # type: ignore[misc]

        # _bucket_key: non-interned default == default returns bare provider;
        # all combinations of (<, >) for workspace_id and connection_name return scoped key
        fresh_ws = DEFAULT_WORKSPACE_ID.encode("ascii").decode("ascii")
        fresh_conn = DEFAULT_CONNECTION_NAME.encode("ascii").decode("ascii")
        assert _bucket_key("jira", fresh_ws, fresh_conn) == "jira"
        for ws, conn in (
            ("aaa", DEFAULT_CONNECTION_NAME),
            ("zzz", DEFAULT_CONNECTION_NAME),
            (DEFAULT_WORKSPACE_ID, "aaa"),
            (DEFAULT_WORKSPACE_ID, "zzz"),
        ):
            assert _bucket_key("jira", ws, conn) == f"jira::{ws}::{conn}"

    def test_fsync_atomic_write_key_reads_nested_dirs_and_rotation_contracts(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # _fsync_dir catches OSError on both os.open and os.fsync
        orig_open = store_mod.os.open
        orig_fsync = store_mod.os.fsync
        monkeypatch.setattr(
            store_mod.os, "open", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("no dir fd"))
        )
        _fsync_dir(tmp_path)
        monkeypatch.setattr(store_mod.os, "open", orig_open)

        monkeypatch.setattr(
            store_mod.os, "fsync", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("no dir fsync"))
        )
        _fsync_dir(tmp_path)
        monkeypatch.setattr(store_mod.os, "fsync", orig_fsync)

        # _atomic_write_bytes unlink(missing_ok=True) when tmp already removed before error
        def remove_and_fail(src: Path, _dst: Path) -> None:
            Path(src).unlink()
            raise OSError("replace failed")

        monkeypatch.setattr(store_mod.os, "replace", remove_and_fail)
        with pytest.raises(OSError, match="replace failed"):
            _atomic_write_bytes(tmp_path / "target.bin", b"data")
        monkeypatch.undo()

        # _key_reads_store missing key -> False; existing key + missing store -> True
        key_file = tmp_path / "k.key"
        missing_store = tmp_path / "no_store.enc"
        assert _key_reads_store(key_file, missing_store) is False
        key_file.write_bytes(generate_master_key())
        assert _key_reads_store(key_file, missing_store) is True

        # Nested directory creation (parents=True) in both __init__ and open()
        k_init = generate_master_key()
        s_init = UserCredentialStore(
            tmp_path / "a" / "b" / "data",
            master_key=k_init,
            master_key_dir=tmp_path / "c" / "d" / "keys",
        )
        assert (tmp_path / "a" / "b" / "data").is_dir()
        assert (tmp_path / "c" / "d" / "keys").is_dir()

        s_open = UserCredentialStore.open(
            tmp_path / "e" / "f" / "data",
            master_key_dir=tmp_path / "g" / "h" / "keys",
        )
        assert (tmp_path / "e" / "f" / "data").is_dir()
        assert (tmp_path / "g" / "h" / "keys").is_dir()

        # list_providers_for_user exact scoping across default (non-interned) and (<, >) scopes
        s_open.set_secret("u1", "jira", "s-def")
        for ws, conn in (
            ("aaa", DEFAULT_CONNECTION_NAME),
            ("zzz", DEFAULT_CONNECTION_NAME),
            (DEFAULT_WORKSPACE_ID, "aaa"),
            (DEFAULT_WORKSPACE_ID, "zzz"),
        ):
            s_open.set_secret("u1", f"p_{ws}_{conn}", "sec", workspace_id=ws, connection_name=conn)

        fresh_ws = DEFAULT_WORKSPACE_ID.encode("ascii").decode("ascii")
        fresh_conn = DEFAULT_CONNECTION_NAME.encode("ascii").decode("ascii")
        assert set(
            s_open.list_providers_for_user(
                "u1", workspace_id=fresh_ws, connection_name=fresh_conn
            ).keys()
        ) == {"jira"}
        for ws, conn in (
            ("aaa", DEFAULT_CONNECTION_NAME),
            ("zzz", DEFAULT_CONNECTION_NAME),
            (DEFAULT_WORKSPACE_ID, "aaa"),
            (DEFAULT_WORKSPACE_ID, "zzz"),
        ):
            assert set(
                s_open.list_providers_for_user("u1", workspace_id=ws, connection_name=conn).keys()
            ) == {f"p_{ws}_{conn}"}

        # repair_interrupted_rotation:
        # 1) live key reads store, pending_store absent & pending_key vanishes before unlink -> returns False
        rot_dir = tmp_path / "rot1"
        s_rot = UserCredentialStore.open(rot_dir)
        s_rot.set_secret("u1", "gh", "tok")
        pending_key = rot_dir / store_mod._PENDING_MASTER_KEY_FILENAME
        pending_key.write_bytes(generate_master_key())
        orig_reads = store_mod._key_reads_store

        def reads_and_removes_pending(kp: Path, sp: Path) -> bool:
            res = orig_reads(kp, sp)
            if res and pending_key.exists():
                pending_key.unlink()
            return res

        monkeypatch.setattr(store_mod, "_key_reads_store", reads_and_removes_pending)
        assert repair_interrupted_rotation(rot_dir) is False
        monkeypatch.setattr(store_mod, "_key_reads_store", orig_reads)

        # 2) staged key reads live store -> promotes staged key and returns True
        new_key = generate_master_key()
        s_rot2 = UserCredentialStore.open(tmp_path / "rot2")
        s_rot2.set_secret("u1", "gh", "tok2")
        old_key_path = (tmp_path / "rot2") / store_mod._MASTER_KEY_FILENAME
        old_key_bytes = old_key_path.read_bytes()
        s_rot2.rotate_master_key(new_key)
        # Simulate crash between ciphertext swap and key swap: restore old live key, put new key in .new
        (tmp_path / "rot2" / store_mod._PENDING_MASTER_KEY_FILENAME).write_bytes(new_key)
        old_key_path.write_bytes(old_key_bytes)
        assert repair_interrupted_rotation(tmp_path / "rot2") is True

        # rotate_master_key verification mismatch (verified != data) & missing_ok=True on pending_store.unlink
        orig_loads = store_mod.json.loads
        pending_store = s_init._data_dir / store_mod._PENDING_STORE_FILENAME
        s_init.set_secret("u1", "gh", "val")

        def tampered_loads(text: str, *args: Any, **kwargs: Any) -> Any:
            if pending_store.exists():
                pending_store.unlink()
            return {"tampered": {"k": "v"}}

        monkeypatch.setattr(store_mod.json, "loads", tampered_loads)
        with pytest.raises(CredentialStoreUnavailable, match="failed verification"):
            s_init.rotate_master_key(generate_master_key())
        monkeypatch.setattr(store_mod.json, "loads", orig_loads)
