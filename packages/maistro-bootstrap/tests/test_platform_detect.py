"""Behavioral tests for maistro_bootstrap.platform_detect."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from maistro_bootstrap import platform_detect as pd


def _fresh(s: str) -> str:
    return s.encode("ascii").decode("ascii")


def test_is_wsl_release_and_proc_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pd.platform, "release", lambda: "5.15.0-microsoft-standard")
    assert pd.is_wsl() is True

    monkeypatch.setattr(pd.platform, "release", lambda: "6.1.0-wsl2")
    assert pd.is_wsl() is True

    monkeypatch.setattr(pd.platform, "release", lambda: "6.8.0-generic")
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, **kw: "Linux version 6.8 microsoft" if str(self) == "/proc/version" else "",
    )
    assert pd.is_wsl() is True

    def raise_oserror(self: Path, **kw: Any) -> str:
        raise OSError("missing")

    monkeypatch.setattr(Path, "read_text", raise_oserror)
    assert pd.is_wsl() is False


def test_linux_distro_guess_quoted_unquoted_missing_and_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(Path, "read_text", lambda self, **kw: 'PRETTY_NAME="Ubuntu 24.04"\n')
    assert pd.linux_distro_guess() == "Ubuntu 24.04"

    monkeypatch.setattr(Path, "read_text", lambda self, **kw: "PRETTY_NAME=ArchLinux\n")
    assert pd.linux_distro_guess() == "ArchLinux"

    monkeypatch.setattr(Path, "read_text", lambda self, **kw: "NAME=NoPretty\n")
    assert pd.linux_distro_guess() is None

    def raise_oserror(self: Path, **kw: Any) -> str:
        raise OSError("no file")

    monkeypatch.setattr(Path, "read_text", raise_oserror)
    assert pd.linux_distro_guess() is None


def test_deployment_hint_all_platforms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pd.platform, "system", lambda: _fresh("Darwin"))
    assert pd.deployment_hint().startswith("macOS:")

    monkeypatch.setattr(pd.platform, "system", lambda: _fresh("Linux"))
    monkeypatch.setattr(pd, "is_wsl", lambda: True)
    assert pd.deployment_hint().startswith("WSL2:")

    monkeypatch.setattr(pd, "is_wsl", lambda: False)
    monkeypatch.setattr(pd, "linux_distro_guess", lambda: "Debian 12")
    assert pd.deployment_hint().startswith("Linux (Debian 12):")

    monkeypatch.setattr(pd, "linux_distro_guess", lambda: None)
    assert pd.deployment_hint().startswith("Linux: install Docker")

    monkeypatch.setattr(pd.platform, "system", lambda: _fresh("Windows"))
    assert pd.deployment_hint().startswith("Windows:")

    for other in ("FreeBSD", "ZZZ-OS"):
        monkeypatch.setattr(pd.platform, "system", lambda o=other: _fresh(o))
        assert pd.deployment_hint().startswith("Unknown platform:")


def test_has_command_and_run_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pd.shutil, "which", lambda name: "/usr/bin/x" if name == "ok" else None)
    assert pd.has_command("ok") is True
    assert pd.has_command("missing") is False

    captured: list[dict[str, Any]] = []

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        captured.append(kwargs)
        if argv == ["ok"]:
            return subprocess.CompletedProcess(argv, 0, stdout="first\nsecond\n", stderr="")
        if argv == ["err"]:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="err1\nerr2\n")
        if argv == ["neg"]:
            return subprocess.CompletedProcess(argv, -1, stdout="", stderr="")
        raise OSError("boom")

    monkeypatch.setattr(pd.subprocess, "run", fake_run)
    assert pd._run_probe(["ok"]) == (True, "first")
    assert captured[-1] == {
        "text": True,
        "capture_output": True,
        "timeout": 2.0,
        "check": False,
    }
    assert pd._run_probe(["err"]) == (False, "err1")
    assert pd._run_probe(["neg"]) == (False, "exit -1")
    assert pd._run_probe(["fail"]) == (False, "boom")


def test_deployment_tier_gate_message_and_runtime_and_sandbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert "Proxmox:" in (pd.deployment_tier_gate_message(_fresh("proxmox")) or "")
    assert "LXC:" in (pd.deployment_tier_gate_message(_fresh("lxc")) or "")
    assert "VM:" in (pd.deployment_tier_gate_message(_fresh("vm")) or "")
    assert pd.deployment_tier_gate_message(_fresh("aaa")) is None
    assert pd.deployment_tier_gate_message(_fresh("zzzz")) is None

    for (d, p), expected in (
        ((True, True), "both"),
        ((True, False), "docker"),
        ((False, True), "podman"),
        ((False, False), "none"),
    ):
        monkeypatch.setattr(pd, "has_command", lambda n, d=d, p=p: d if n == "docker" else p)
        assert pd.detect_container_runtime()[0] == expected

    monkeypatch.setattr(pd, "has_command", lambda n: n == "bwrap")
    assert "is installed" in pd.sandbox_readiness()["summary"]
    monkeypatch.setattr(pd, "has_command", lambda n: False)
    assert "is not installed" in pd.sandbox_readiness()["summary"]


def test_environment_report_admin_hyperv_virtualization_and_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pd, "_run_probe", lambda argv, timeout=2.0: (True, "v1"))
    monkeypatch.setattr(pd, "linux_distro_guess", lambda: None)
    monkeypatch.setattr(pd, "detect_container_runtime", lambda: ("docker", "hint"))
    monkeypatch.setattr(pd, "sandbox_readiness", lambda: {"sandbox_binary_present": False})

    # Non-root POSIX (uid 1, uid -1, uid 1000) with no virtualization -> none-detected
    monkeypatch.setattr(pd.platform, "system", lambda: _fresh("Linux"))
    monkeypatch.setattr(pd.platform, "release", lambda: "6.8.0-generic")
    monkeypatch.setattr(pd, "is_wsl", lambda: False)
    monkeypatch.setattr(Path, "exists", lambda self: False)
    monkeypatch.setattr(pd, "has_command", lambda n: n == "powershell.exe")
    for uid in (1, -1, 1000):
        monkeypatch.setattr(pd, "os", SimpleNamespace(geteuid=lambda u=uid: u))
        rep = pd.environment_report()
        assert rep["admin_available"] is False
        assert "not root/admin" in rep["admin_hint"]
        assert rep["hyperv_hint"] is False
        assert rep["virtualization"] == ["none-detected"]

    # Opposite half of hyperv `and`: microsoft release without powershell.exe -> False
    monkeypatch.setattr(pd.platform, "release", lambda: "5.15-microsoft")
    monkeypatch.setattr(pd, "has_command", lambda n: False)
    rep_no_ps = pd.environment_report()
    assert rep_no_ps["hyperv_hint"] is False

    # Root POSIX with kvm + hyperv + wsl2
    monkeypatch.setattr(pd, "os", SimpleNamespace(geteuid=lambda: 0))
    monkeypatch.setattr(Path, "exists", lambda self: str(self) == "/dev/kvm")
    monkeypatch.setattr(pd, "has_command", lambda n: n == "powershell.exe")
    monkeypatch.setattr(pd, "is_wsl", lambda: True)
    rep_root = pd.environment_report()
    assert rep_root["admin_available"] is True
    assert "running as root" in rep_root["admin_hint"]
    assert rep_root["virtualization"] == ["kvm", "hyperv/wsl", "wsl2"]

    # Platform without os.geteuid: Windows admin True/False and non-Windows (< and > "windows")
    monkeypatch.setattr(pd, "os", SimpleNamespace())
    monkeypatch.setattr(Path, "exists", lambda self: False)
    monkeypatch.setattr(pd, "is_wsl", lambda: False)
    monkeypatch.setattr(pd, "has_command", lambda n: False)

    monkeypatch.setattr(pd.platform, "system", lambda: _fresh("Windows"))
    monkeypatch.setattr(
        pd,
        "_run_probe",
        lambda argv, timeout=2.0: (True, "ok") if argv[0] == "net" else (False, ""),
    )
    rep_win_ok = pd.environment_report()
    assert rep_win_ok["admin_available"] is True
    assert rep_win_ok["admin_hint"] == "Windows admin available"

    monkeypatch.setattr(pd, "_run_probe", lambda argv, timeout=2.0: (False, "denied"))
    rep_win_no = pd.environment_report()
    assert rep_win_no["admin_available"] is False
    assert rep_win_no["admin_hint"] == "Windows admin not detected"

    for other_sys in ("AAA-OS", "ZZZ-OS"):
        monkeypatch.setattr(pd.platform, "system", lambda o=other_sys: _fresh(o))
        rep_other = pd.environment_report()
        assert rep_other["admin_available"] is False
        assert "not root/admin" in rep_other["admin_hint"]
