"""The opt-in dev bootstrap generates unique keys, never a shared value (#858)."""

from __future__ import annotations

import inspect
import os
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest

from .. import provision as provision_mod
from ..provision import KEY_ENV_NAME, generate_service_key, main, store_key_env_line


def test_generated_keys_are_unique_and_prefixed() -> None:
    keys = {generate_service_key() for _ in range(64)}
    assert len(keys) == 64
    assert all(k.startswith("sk-svc-turing-") for k in keys)


def test_generated_key_is_never_a_known_shared_value() -> None:
    key = generate_service_key()
    assert key != "sk-svc-turing-dev-" + "internal"
    assert generate_service_key() != key


def test_env_file_storage_is_opt_in_and_0600(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / ".env.turing"
    assert main(["--env-file", str(env_file)]) == 0
    assert env_file.stat().st_mode & 0o777 == 0o600
    content = env_file.read_text(encoding="utf-8")
    assert content.startswith(f"{KEY_ENV_NAME}=sk-svc-turing-")
    # The same key printed on stdout is the one stored — no silent divergence.
    stored = content.strip().split("=", 1)[1]
    assert capsys.readouterr().out.strip() == stored


def test_existing_entry_requires_explicit_force(tmp_path: Path) -> None:
    env_file = tmp_path / ".env.turing"
    env_file.write_text(f"{KEY_ENV_NAME}=old-key\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        main(["--env-file", str(env_file)])
    assert "old-key" in env_file.read_text(encoding="utf-8")
    assert main(["--env-file", str(env_file), "--force"]) == 0
    content = env_file.read_text(encoding="utf-8")
    assert "old-key" not in content
    assert content.startswith(f"{KEY_ENV_NAME}=sk-svc-turing-")
    assert env_file.stat().st_mode & 0o777 == 0o600


def test_store_preserves_unrelated_env_lines(tmp_path: Path) -> None:
    env_file = tmp_path / ".env.turing"
    env_file.write_text("TURING_SELF_ID=astro\nOTHER=keep\n", encoding="utf-8")
    store_key_env_line(env_file, "sk-svc-turing-new", force=False)
    content = env_file.read_text(encoding="utf-8")
    assert "TURING_SELF_ID=astro" in content
    assert "OTHER=keep" in content
    assert f"{KEY_ENV_NAME}=sk-svc-turing-new" in content


def test_store_drops_trailing_blank_lines(tmp_path: Path) -> None:
    env_file = tmp_path / ".env.turing"
    env_file.write_text("OTHER=keep\n\n\n", encoding="utf-8")
    store_key_env_line(env_file, "sk-svc-turing-new", force=False)
    lines = env_file.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "OTHER=keep"
    assert lines[-1].startswith(f"{KEY_ENV_NAME}=")
    assert "" not in lines[1:]


def test_unwritable_env_file_location_exits_2(tmp_path: Path) -> None:
    missing_dir = tmp_path / "nope"
    with pytest.raises(SystemExit) as excinfo:
        store_key_env_line(missing_dir / ".env.turing", "sk-svc-turing-new", force=False)
    assert excinfo.value.code == 2


def test_plain_invocation_prints_the_key_and_guidance(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip().startswith("sk-svc-turing-")
    assert KEY_ENV_NAME in captured.err


def test_module_main_guard_invokes_the_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    monkeypatch.setattr(sys, "argv", ["backend.provision"])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("backend.provision", run_name="__main__")
    assert excinfo.value.code == 0


def test_provision_mutation_hardening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Exact 32-byte entropy argument to secure_urlsafe (L32).
    seen_n: list[int] = []
    real_urlsafe = provision_mod.secure_urlsafe

    def _spy_urlsafe(n: int) -> str:
        seen_n.append(n)
        return real_urlsafe(n)

    monkeypatch.setattr(provision_mod, "secure_urlsafe", _spy_urlsafe)
    _ = generate_service_key()
    assert seen_n == [32]

    # Keyword-only `force` parameter (L35).
    assert (
        inspect.signature(store_key_env_line).parameters["force"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # Lexicographically larger key name must NOT match KEY_ENV_NAME (L47 `==` vs `>=`).
    env_file = tmp_path / ".env.lex"
    env_file.write_text("ZZZ_OTHER=keep\n", encoding="utf-8")
    store_key_env_line(env_file, "sk-svc-turing-a", force=False)
    assert env_file.read_text(encoding="utf-8").splitlines() == [
        "ZZZ_OTHER=keep",
        f"{KEY_ENV_NAME}=sk-svc-turing-a",
    ]

    # Rotating with force=True sets replaced=True (no duplicate append, L53) and breaks after first match (L54).
    dup_file = tmp_path / ".env.dup"
    dup_file.write_text(f"{KEY_ENV_NAME}=first\n{KEY_ENV_NAME}=second\n", encoding="utf-8")
    store_key_env_line(dup_file, "sk-svc-turing-rot", force=True)
    assert dup_file.read_text(encoding="utf-8").splitlines() == [
        f"{KEY_ENV_NAME}=sk-svc-turing-rot",
        f"{KEY_ENV_NAME}=second",
    ]

    # Exact os.open flags (including O_TRUNC) and initial 0o600 creation mode (L61).
    open_calls: list[tuple[int, int]] = []
    real_open = os.open

    def _spy_open(path: Any, flags: int, mode: int = 0o777) -> int:
        open_calls.append((flags, mode))
        return real_open(path, flags, mode)

    monkeypatch.setattr(provision_mod.os, "open", _spy_open)
    store_key_env_line(tmp_path / ".env.mode", "sk-svc-turing-m", force=False)
    assert open_calls == [(os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)]

    # Main guard must NOT run for a name < "__main__" (L109 `==` vs `<=`).
    runpy.run_module("backend.provision", run_name="A_NOT_MAIN")
