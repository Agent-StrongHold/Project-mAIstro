"""SPEC-011: Secrets Vault — age-encrypted file unlocked by admin keypair.

These tests define the contract that the vault implementation must satisfy.
All tests should FAIL until the vault module is implemented.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

import maistro.vault as vault_mod


@pytest.fixture()
def tmp_vault_dir(tmp_path: Path) -> Path:
    vault_dir = tmp_path / "conductor"
    vault_dir.mkdir()
    return vault_dir


@pytest.fixture()
def age_keypair(tmp_vault_dir: Path) -> dict[str, str]:
    if not _has_age():
        pytest.skip("age not installed")

    result = subprocess.run(
        ["age-keygen"],
        capture_output=True,
        text=True,
        check=True,
    )
    secret_key = result.stdout.strip()
    public_key = secret_key.split("# public key: ")[1].split("\n")[0]

    key_file = tmp_vault_dir / "admin.key"
    key_file.write_text(secret_key)
    key_file.chmod(0o600)

    return {"secret_key": secret_key, "public_key": public_key, "key_file": str(key_file)}


def _has_age() -> bool:
    return shutil.which("age") is not None and shutil.which("age-keygen") is not None


age_required = pytest.mark.skipif(not _has_age(), reason="age not installed")


class TestVaultPublicKeyAPI:
    """AC: secrets.use(name, callback) is the ONLY public API."""

    def test_no_secret_access_methods_besides_use(self) -> None:
        from maistro.vault import Vault

        for forbidden in ("get", "get_secret", "read", "read_secret", "fetch"):
            assert not hasattr(Vault, forbidden), f"Vault must not have '{forbidden}' method"

    def test_no_get_method_on_vault(self) -> None:
        from maistro.vault import Vault

        assert not hasattr(Vault, "get")
        assert not hasattr(Vault, "get_secret")

    def test_use_calls_callback_with_secret_value(
        self, tmp_vault_dir: Path, age_keypair: dict[str, str]
    ) -> None:
        from maistro.vault import Vault

        vault_file = tmp_vault_dir / "secrets.age"
        plaintext = "api_key_abc123\n"
        subprocess.run(
            ["age", "-r", age_keypair["public_key"], "-o", str(vault_file)],
            input=plaintext,
            text=True,
            check=True,
        )

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=age_keypair["key_file"],
        )
        result: str | None = None

        def capture(val: str) -> None:
            nonlocal result
            result = val

        vault.use("api_key_abc123", capture)
        assert result == "api_key_abc123"

    def test_use_returns_callback_result(
        self, tmp_vault_dir: Path, age_keypair: dict[str, str]
    ) -> None:
        from maistro.vault import Vault

        vault_file = tmp_vault_dir / "secrets.age"
        subprocess.run(
            ["age", "-r", age_keypair["public_key"], "-o", str(vault_file)],
            input="my_secret_value\n",
            text=True,
            check=True,
        )

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=age_keypair["key_file"],
        )
        ret = vault.use("my_secret_value", lambda v: v.upper())
        assert ret == "MY_SECRET_VALUE"


class TestVaultEncryption:
    """AC: Vault file is encrypted to admin's public key."""

    @age_required
    def test_vault_file_is_age_encrypted(
        self, tmp_vault_dir: Path, age_keypair: dict[str, str]
    ) -> None:
        from maistro.vault import Vault

        vault_file = tmp_vault_dir / "secrets.age"
        plaintext = "sk-test-key-12345\n"
        subprocess.run(
            ["age", "-r", age_keypair["public_key"], "-o", str(vault_file)],
            input=plaintext,
            text=True,
            check=True,
        )

        raw = vault_file.read_bytes()
        assert raw.startswith(b"age-encryption.org/v1\n")

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=age_keypair["key_file"],
        )
        vault.use("sk-test-key-12345", lambda v: None)

    def test_vault_unavailable_raises_on_missing_key(self, tmp_vault_dir: Path) -> None:
        from maistro.vault import Vault, VaultUnavailableError

        vault_file = tmp_vault_dir / "secrets.age"
        vault_file.write_text("garbage")

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=str(tmp_vault_dir / "nonexistent.key"),
        )
        with pytest.raises(VaultUnavailableError, match="VAULT_UNAVAILABLE"):
            vault.use("any_key", lambda v: None)

    def test_vault_unavailable_raises_on_missing_file(self, tmp_vault_dir: Path) -> None:
        from maistro.vault import Vault, VaultUnavailableError

        vault = Vault(
            vault_path=str(tmp_vault_dir / "nonexistent.age"),
            identity_path=str(tmp_vault_dir / "nonexistent.key"),
        )
        with pytest.raises(VaultUnavailableError, match="VAULT_UNAVAILABLE"):
            vault.use("any_key", lambda v: None)


class TestVaultFailClosed:
    """AC: Conductor refuses to start with an empty or partial vault — fail-closed."""

    def test_missing_required_secret_raises(
        self, tmp_vault_dir: Path, age_keypair: dict[str, str]
    ) -> None:
        from maistro.vault import SecretMissingError, Vault

        vault_file = tmp_vault_dir / "secrets.age"
        subprocess.run(
            ["age", "-r", age_keypair["public_key"], "-o", str(vault_file)],
            input="existing_secret\n",
            text=True,
            check=True,
        )

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=age_keypair["key_file"],
        )
        with pytest.raises(SecretMissingError, match="SECRET_MISSING"):
            vault.use("nonexistent_secret_name", lambda v: None)


class TestVaultCredentialPrefixScanning:
    """AC: Bouncer pattern set is the first 8 bytes of SHA-256 of each credential."""

    def test_credential_prefix_derivation(self) -> None:
        import hashlib

        from maistro.vault import credential_prefix

        value = "sk-super-secret-api-key"
        expected = hashlib.sha256(value.encode()).digest()[:8]
        assert credential_prefix(value) == expected

    def test_prefix_is_deterministic(self) -> None:
        from maistro.vault import credential_prefix

        assert credential_prefix("same_value") == credential_prefix("same_value")

    def test_different_values_different_prefixes(self) -> None:
        from maistro.vault import credential_prefix

        assert credential_prefix("value_a") != credential_prefix("value_b")


class TestVaultAuditTrail:
    """AC: All vault mutations are admin-signed and recorded."""

    def test_add_secret_records_audit_entry(
        self, tmp_vault_dir: Path, age_keypair: dict[str, str]
    ) -> None:
        from maistro.vault import Vault

        vault_file = tmp_vault_dir / "secrets.age"
        subprocess.run(
            ["age", "-r", age_keypair["public_key"], "-o", str(vault_file)],
            input="initial_value\n",
            text=True,
            check=True,
        )

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=age_keypair["key_file"],
        )
        vault.add("new_key", "new_value")
        entries = vault.audit_log()
        assert any(e["action"] == "add" and e["key"] == "new_key" for e in entries)

    def test_remove_secret_records_audit_entry(
        self, tmp_vault_dir: Path, age_keypair: dict[str, str]
    ) -> None:
        from maistro.vault import Vault

        vault_file = tmp_vault_dir / "secrets.age"
        subprocess.run(
            ["age", "-r", age_keypair["public_key"], "-o", str(vault_file)],
            input="to_remove\n",
            text=True,
            check=True,
        )

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=age_keypair["key_file"],
        )
        vault.remove("to_remove")
        entries = vault.audit_log()
        assert any(e["action"] == "remove" for e in entries)


class TestVaultMutationPrefixRefresh:
    """AC: Bouncer pattern set regenerated within 100ms of any vault mutation."""

    def test_prefix_set_updates_after_add(
        self, tmp_vault_dir: Path, age_keypair: dict[str, str]
    ) -> None:
        import time

        from maistro.vault import Vault

        vault_file = tmp_vault_dir / "secrets.age"
        subprocess.run(
            ["age", "-r", age_keypair["public_key"], "-o", str(vault_file)],
            input="existing\n",
            text=True,
            check=True,
        )

        vault = Vault(
            vault_path=str(vault_file),
            identity_path=age_keypair["key_file"],
        )

        before = vault.credential_prefixes()
        t0 = time.monotonic()
        vault.add("new_one", "new_secret_value")
        elapsed_ms = (time.monotonic() - t0) * 1000

        after = vault.credential_prefixes()
        assert len(after) > len(before)
        assert elapsed_ms < 100


class TestVaultUnitMutationHardening:
    """Offline unit coverage for parsing, serialization, init_vault, and subprocess seams."""

    def test_parse_and_serialize_secrets_handle_comments_blanks_and_embedded_equals(self) -> None:
        parsed = vault_mod._parse_secrets(
            "\n# comment header\n\nSPACED = a = b = c\nCOMPACT=x=y=z\nBARE_ONLY\n"
        )
        assert parsed == {
            "SPACED": "a = b = c",
            "COMPACT": "x=y=z",
            "BARE_ONLY": "BARE_ONLY",
        }

        assert vault_mod._serialize_secrets({}) == ""
        same_val = "".join(list("same"))
        serialized = vault_mod._serialize_secrets({"same": same_val, "aaa": "zzz", "zzz": "aaa"})
        assert serialized == "same\naaa = zzz\nzzz = aaa\n"

    def test_init_vault_paths_toolchain_checks_and_errors(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        existing_v = tmp_path / "v.age"
        existing_k = tmp_path / "k.key"
        existing_v.write_bytes(b"enc")
        existing_k.write_text("# public key: age1pk\n")

        # Both exist -> returns False without requiring age on PATH.
        monkeypatch.setattr(shutil, "which", lambda _name: None)
        assert vault_mod.init_vault(existing_v, existing_k) is False

        # Missing either binary raises when vault or identity is absent.
        missing_v = tmp_path / "missing.age"
        monkeypatch.setattr(
            shutil, "which", lambda name: "/bin/age-keygen" if name == "age-keygen" else None
        )
        with pytest.raises(vault_mod.VaultUnavailableError, match="not found on PATH"):
            vault_mod.init_vault(missing_v, existing_k)

        monkeypatch.setattr(shutil, "which", lambda name: "/bin/age" if name == "age" else None)
        with pytest.raises(vault_mod.VaultUnavailableError, match="not found on PATH"):
            vault_mod.init_vault(missing_v, existing_k)

        # Full creation in nested nonexistent directory checks parents=True, capture_output=True, check=True.
        monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
        calls: list[tuple[list[str], dict[str, object]]] = []

        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            calls.append((cmd, kwargs))
            assert kwargs.get("capture_output") is True
            assert kwargs.get("check") is True
            if cmd[0] == "age-keygen":
                Path(cmd[2]).write_text("# public key: age1created\n")
            elif cmd[0] == "age":
                Path(cmd[4]).write_bytes(b"age-ciphertext")
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

        monkeypatch.setattr(vault_mod.subprocess, "run", fake_run)
        nested_v = tmp_path / "a" / "b" / "secrets.age"
        nested_k = tmp_path / "a" / "b" / "admin.key"
        assert vault_mod.init_vault(nested_v, nested_k) is True
        assert [c[0][0] for c in calls] == ["age-keygen", "age"]

        # Parent already exists, only identity missing (vault exists) -> exist_ok=True and skips age encrypt.
        calls.clear()
        only_v = tmp_path / "only.age"
        only_v.write_bytes(b"already")
        new_k = tmp_path / "new.key"
        assert vault_mod.init_vault(only_v, new_k) is True
        assert [c[0][0] for c in calls] == ["age-keygen"]

        # Only vault missing (identity exists) -> skips age-keygen and runs age encrypt.
        calls.clear()
        new_v = tmp_path / "new.age"
        assert vault_mod.init_vault(new_v, new_k) is True
        assert [c[0][0] for c in calls] == ["age"]

        # age-keygen failure wraps CalledProcessError in VaultUnavailableError.
        def fail_keygen(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.CalledProcessError(1, cmd, stderr=b"keygen-broken")

        monkeypatch.setattr(vault_mod.subprocess, "run", fail_keygen)
        with pytest.raises(vault_mod.VaultUnavailableError, match="keygen-broken"):
            vault_mod.init_vault(tmp_path / "err.age", tmp_path / "err.key")

    def test_vault_load_and_write_subprocess_contracts_and_error_wrapping(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        v_file = tmp_path / "secrets.age"
        k_file = tmp_path / "admin.key"
        v_file.write_bytes(b"ciphertext")
        k_file.write_text("# public key: age1pk\n")

        # FileNotFoundError on decrypt raises VaultUnavailableError.
        def raise_fnf(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            raise FileNotFoundError("age")

        monkeypatch.setattr(vault_mod.subprocess, "run", raise_fnf)
        with pytest.raises(vault_mod.VaultUnavailableError, match="age command not found"):
            vault_mod.Vault(v_file, k_file).has("k")

        # CalledProcessError on decrypt raises VaultUnavailableError.
        def raise_cpe(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.CalledProcessError(1, cmd, stderr=b"bad-decrypt")

        monkeypatch.setattr(vault_mod.subprocess, "run", raise_cpe)
        with pytest.raises(vault_mod.VaultUnavailableError, match="bad-decrypt"):
            vault_mod.Vault(v_file, k_file).has("k")

        # Happy decrypt + re-encrypt checks check=True and capture_output=True on both seams.
        seen: list[tuple[list[str], dict[str, object]]] = []

        def fake_rw(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            seen.append((cmd, kwargs))
            assert kwargs.get("check") is True
            assert kwargs.get("capture_output") is True
            if "-d" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=b"k1 = v1\n", stderr=b"")
            return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

        monkeypatch.setattr(vault_mod.subprocess, "run", fake_rw)
        vault = vault_mod.Vault(v_file, k_file)
        assert vault.has("k1") is True
        vault.add("k2", "v2")
        assert len(seen) == 2

        # CalledProcessError on _write raises RuntimeError with stderr text.
        def fail_write(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.CalledProcessError(1, cmd, stderr=b"reencrypt-boom")

        monkeypatch.setattr(vault_mod.subprocess, "run", fail_write)
        with pytest.raises(RuntimeError, match="reencrypt-boom"):
            vault.add("k3", "v3")
