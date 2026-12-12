"""The sandbox ladder is a measurement, not a claim (ADR-093, #76).

Before this the subsystem had a selector, five policies and one fake backend,
and nothing assembled them. Every property the ladder promises — strongest tier
wins, weaker tiers refuse, nothing runs when nothing is available — was
therefore unfalsifiable in a shipped configuration: no caller built a selector,
so no caller could be refused by one.

Two things are separated deliberately here. Whether `bwrap` *isolates* is the
kernel's job and is asserted only where `bwrap` exists. Which flags it is given
is this repository's job, and is asserted everywhere, because that is the whole
security content of a Tier-3 backend and it would otherwise go unverified on
every machine without bubblewrap installed — which is most of them.
"""

from __future__ import annotations

import shutil
import signal
from pathlib import Path

import pytest

from maistro.sandbox import (
    UNTRUSTED_CODE,
    HostCapabilities,
    NoSuitableBackendError,
    SandboxConfig,
    SandboxSelector,
    TierMismatchError,
    build_selector,
    detect_host_capabilities,
)
from maistro.sandbox.backends.bubblewrap import (
    BubblewrapSandboxBackend,
    BubblewrapUnavailableError,
)
from maistro.sandbox.backends.fake import FakeSandboxBackend
from maistro.sandbox.backends.kata import KataUnavailableError
from maistro.sandbox.network import EgressGrant, EgressMode
from maistro.sandbox.policy import IsolationTier, WorkloadPolicy

#: Capability, not binary presence. A host can have `bwrap` on PATH and be
#: unable to build the namespace with it -- Ubuntu 24.04 restricting
#: unprivileged user namespaces is the case that taught us -- and a suite
#: keyed on `which` would run the kernel assertions there and fail. The skip
#: reason carries the probe's own note, so a host that fails under the
#: enforced rlimits (#1235) reports *why* instead of a bare "skipped".
_capabilities = detect_host_capabilities()
HAS_BWRAP = _capabilities.supports("bubblewrap")
_BWRAP_SKIP_REASON = "this host cannot build a bubblewrap sandbox"
if not HAS_BWRAP and _capabilities.notes.get("bubblewrap"):
    _BWRAP_SKIP_REASON += f": {_capabilities.notes['bubblewrap']}"
requires_bwrap = pytest.mark.skipif(HAS_BWRAP is False, reason=_BWRAP_SKIP_REASON)


def _caps(*tiers: IsolationTier) -> HostCapabilities:
    return HostCapabilities(tiers=tuple(tiers), notes={})


# --- the fail-open the selector used to permit --------------------------------


def test_a_backend_cannot_be_registered_as_a_stronger_boundary() -> None:
    """The hole this closes: `register("vm", FakeSandboxBackend())` was legal.

    That single call made in-process `subprocess.run` satisfy `UNTRUSTED_CODE`,
    whose entire stated reason is that model-generated code must run behind a
    VM boundary — and everything downstream trusts the tier, so nothing else
    would have caught it.
    """
    selector = SandboxSelector()

    with pytest.raises(TierMismatchError, match="cannot be relabelled"):
        selector.register("vm", FakeSandboxBackend())

    assert selector.available_tiers == []


def test_a_backend_registered_at_its_declared_tier_is_accepted() -> None:
    selector = SandboxSelector()

    selector.register("fake", FakeSandboxBackend())

    assert selector.available_tiers == ["fake"]


# --- detection reports what is there, not what is hoped for -------------------


def test_detection_names_a_reason_for_every_absent_tier() -> None:
    """An absent tier without a reason is indistinguishable from an unasked
    question, and the operator reading this is trying to find out which."""
    caps = detect_host_capabilities()

    for tier in ("vm", "gvisor", "bubblewrap"):
        assert caps.supports(tier) or caps.notes.get(tier)


def test_kvm_present_but_unopenable_is_not_hardware_virtualization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the daemon-spawn evidence, an unopenable device is no tier.
    `/dev/kvm` is routinely visible inside a container with no access to it,
    and a host reporting Tier 1 on the strength of a visible device node
    fails at spawn — after the policy check that existed to prevent exactly
    that. Here the Kata profile is absent entirely, so there is nothing left
    to probe with and the device note is the answer."""
    from maistro.sandbox import detect

    monkeypatch.setattr(detect.Path, "exists", lambda _self: True)
    monkeypatch.setattr(detect.os, "access", lambda *_a, **_k: False)
    monkeypatch.setattr(detect, "_which", lambda _binary: None)

    caps = detect.detect_host_capabilities()

    assert not caps.supports("vm")
    assert "not readable/writable" in caps.notes["vm"]


def test_kvm_unopenable_but_daemon_evidenced_kata_spawn_is_tier_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Kata guest is booted by the daemon's own runtime shim, not by this
    process — so an unopenable device does not by itself deny the tier when
    the profile is otherwise present. The probe answers with the strongest
    evidence there is: an actual daemon-mediated Kata spawn."""
    import subprocess

    from maistro.sandbox import detect

    monkeypatch.setattr(detect, "_kvm_usable", lambda: (False, "/dev/kvm not openable"))
    monkeypatch.setattr(detect, "_which", lambda name: f"/usr/bin/{name}")

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(
                args=argv, returncode=0, stdout=b'{"kata":{}}', stderr=b""
            )
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(args=argv, returncode=0, stdout=b"", stderr=b"")
        assert (
            argv[1] == "run" and "--runtime" in argv and argv[argv.index("--runtime") + 1] == "kata"
        )
        assert "--network" in argv and argv[argv.index("--network") + 1] == "none"
        return subprocess.CompletedProcess(args=argv, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, note = detect._probe_vm(SandboxConfig())

    assert ok is True
    assert note == ""


def test_the_daemon_spawn_probe_reports_a_failed_kata_run_as_tier_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A daemon that accepts the profile but cannot boot the guest is Tier 1
    absent, with the daemon's own error as the reason."""
    import subprocess

    from maistro.sandbox import detect

    monkeypatch.setattr(detect, "_kvm_usable", lambda: (False, "/dev/kvm not openable"))
    monkeypatch.setattr(detect, "_which", lambda name: f"/usr/bin/{name}")

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(
                args=argv, returncode=0, stdout=b'{"kata":{}}', stderr=b""
            )
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(args=argv, returncode=0, stdout=b"", stderr=b"")
        return subprocess.CompletedProcess(
            args=argv, returncode=126, stdout=b"", stderr=b"kata: failed to launch VM\n"
        )

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, note = detect._probe_vm(SandboxConfig())

    assert ok is False
    assert "Kata daemon spawn probe failed" in note
    assert "failed to launch VM" in note


def test_the_daemon_spawn_probe_never_pulls_an_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Detection is safe to run at startup on every host: no probe may pull
    from a registry. With no locally present probe image the tier reads as
    absent, and the reason names the way to give the probe one."""
    import subprocess

    from maistro.sandbox import detect

    monkeypatch.setattr(detect, "_kvm_usable", lambda: (False, "/dev/kvm not openable"))
    monkeypatch.setattr(detect, "_which", lambda name: f"/usr/bin/{name}")
    inspected: list[list[str]] = []

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(
                args=argv, returncode=0, stdout=b'{"kata":{}}', stderr=b""
            )
        if argv[1:3] == ["image", "inspect"]:
            inspected.append(argv)
            return subprocess.CompletedProcess(
                args=argv, returncode=1, stdout=b"", stderr=b"No such image"
            )
        raise AssertionError(f"no run should be attempted, got {argv}")

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, note = detect._probe_vm(SandboxConfig())

    assert ok is False
    assert inspected, "probe images should have been inspected locally"
    assert "no probe image is locally available" in note


def test_the_daemon_spawn_probe_runs_an_operator_probe_image_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SANDBOX_KATA_PROBE_IMAGE heads the candidate list and runs bare — the
    operator promises its default entrypoint exits 0."""
    import subprocess

    from maistro.sandbox import detect

    monkeypatch.setenv("SANDBOX_KATA_PROBE_IMAGE", "registry.local/probe:latest")
    monkeypatch.setattr(detect, "_kvm_usable", lambda: (False, "/dev/kvm not openable"))
    monkeypatch.setattr(detect, "_which", lambda name: f"/usr/bin/{name}")
    runs: list[list[str]] = []

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(
                args=argv, returncode=0, stdout=b'{"kata":{}}', stderr=b""
            )
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(args=argv, returncode=0, stdout=b"", stderr=b"")
        runs.append(argv)
        return subprocess.CompletedProcess(args=argv, returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, _note = detect._probe_vm(SandboxConfig())

    assert ok is True
    assert runs and runs[0][-1] == "registry.local/probe:latest"


def test_a_real_daemon_mediated_kata_spawn_evidences_the_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LIVE receipt (skips without the deployment profile): the probe really
    boots a Kata guest through the daemon — no mock anywhere in the path."""
    import shutil
    import subprocess

    from maistro.sandbox import detect

    docker = shutil.which("docker")
    if shutil.which(detect.KATA_RUNTIME_BINARY) is None or docker is None:
        pytest.skip("Kata deployment profile not installed on this host")
    info = subprocess.run(
        [docker, "info", "--format", "{{json .Runtimes}}"], capture_output=True, timeout=15
    )
    if info.returncode != 0 or b"kata" not in info.stdout.lower():
        pytest.skip("docker daemon does not list a Kata runtime")
    if not any(
        subprocess.run(
            [docker, "image", "inspect", image], capture_output=True, timeout=15
        ).returncode
        == 0
        for image, _cmd in detect.KATA_PROBE_IMAGES
    ):
        pytest.skip("no local probe image to evidence the spawn")

    ok, note = detect._probe_kata_daemon_spawn(docker)

    assert ok is True, note


def test_kvm_usable_with_a_daemon_evidenced_kata_profile_is_tier_1(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When this process can open /dev/kvm itself and the daemon lists Kata,
    the tier is claimed without paying for a guest boot: the device the probe
    checked and the runtime the daemon reported are the evidence."""
    import subprocess

    from maistro.sandbox import detect

    monkeypatch.setattr(detect, "_kvm_usable", lambda: (True, ""))
    monkeypatch.setattr(detect, "_which", lambda name: f"/usr/bin/{name}")
    spawned: list[list[str]] = []

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["info", "--format"]:
            return subprocess.CompletedProcess(
                args=argv, returncode=0, stdout=b'{"kata":{}}', stderr=b""
            )
        spawned.append(argv)
        raise AssertionError(f"no spawn should be attempted, got {argv}")

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, note = detect._probe_vm(SandboxConfig())

    assert ok is True
    assert note == ""
    assert not spawned, "an openable device must not pay for a guest boot"


def test_the_daemon_spawn_probe_survives_an_inspect_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A docker CLI that cannot even answer `image inspect` — a daemon that
    vanished mid-probe — reads as Tier 1 absent with the reason. Like every
    probe here, detection never aborts the caller that asked the question."""
    import subprocess

    from maistro.sandbox import detect

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert argv[1:3] == ["image", "inspect"]
        raise OSError("docker daemon vanished mid-probe")

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, note = detect._probe_kata_daemon_spawn("/usr/bin/docker")

    assert ok is False
    assert "could not inspect images" in note
    assert "vanished mid-probe" in note


def test_the_daemon_spawn_probe_survives_a_spawn_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A guest boot that wedges past the probe's bounded timeout — the exact
    case KATA_SPAWN_PROBE_TIMEOUT_S exists for — reads as Tier 1 absent with
    the timeout in the reason, and never hangs detection."""
    import subprocess

    from maistro.sandbox import detect

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(args=argv, returncode=0, stdout=b"", stderr=b"")
        assert argv[1] == "run" and "--runtime" in argv
        raise subprocess.TimeoutExpired(cmd=argv, timeout=detect.KATA_SPAWN_PROBE_TIMEOUT_S)

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, note = detect._probe_kata_daemon_spawn("/usr/bin/docker")

    assert ok is False
    assert "could not run" in note
    assert str(detect.KATA_SPAWN_PROBE_TIMEOUT_S) in note


def test_the_daemon_spawn_probe_names_the_exit_code_when_the_daemon_is_silent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Kata runtime that fails without writing to stderr still gets a usable
    reason: the exit code, not an empty string."""
    import subprocess

    from maistro.sandbox import detect

    def scripted_run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:3] == ["image", "inspect"]:
            return subprocess.CompletedProcess(args=argv, returncode=0, stdout=b"", stderr=b"")
        return subprocess.CompletedProcess(args=argv, returncode=1, stdout=b"", stderr=b"")

    monkeypatch.setattr(detect.subprocess, "run", scripted_run)

    ok, note = detect._probe_kata_daemon_spawn("/usr/bin/docker")

    assert ok is False
    assert "Kata daemon spawn probe failed" in note
    assert "exit code 1" in note


def test_kvm_without_a_vmm_is_not_hardware_virtualization(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KVM is necessary and not sufficient: something has to drive it."""
    from maistro.sandbox import detect

    monkeypatch.setattr(detect, "_kvm_usable", lambda: (True, ""))
    monkeypatch.setattr(detect, "_which", lambda _binary: None)

    caps = detect.detect_host_capabilities()

    assert not caps.supports("vm")
    assert "no VMM found" in caps.notes["vm"]


# --- assembly, and the fail-closed rule ---------------------------------------


def test_a_host_with_nothing_refuses_every_workload() -> None:
    """ADR-093: "if none of the above is present, refuse to execute. There is
    no bare-subprocess tier." """
    selector = build_selector(capabilities=_caps())

    assert selector.available_tiers == []
    with pytest.raises(NoSuitableBackendError):
        selector.select(UNTRUSTED_CODE)


def test_the_fake_is_never_registered_automatically() -> None:
    """A dev convenience that appears without being asked for is how a
    production host ends up "isolating" nothing."""
    assert build_selector(capabilities=_caps()).available_tiers == []
    assert build_selector(capabilities=_caps(), allow_fake=True).available_tiers == ["fake"]


def test_a_bubblewrap_host_still_refuses_untrusted_code() -> None:
    """Tier 3 is a guardrail against accidents, not a boundary against hostile
    code, and ADR-093 says so. The ladder must refuse rather than quietly
    landing model-generated code on the weakest rung it happens to have."""
    caps = _caps("bubblewrap")
    if not HAS_BWRAP:
        pytest.skip("bubblewrap is not installed; construction would refuse first")

    selector = build_selector(capabilities=caps)

    assert selector.strongest_tier == "bubblewrap"
    with pytest.raises(NoSuitableBackendError):
        selector.select(UNTRUSTED_CODE)


def test_detection_and_construction_can_disagree_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A binary can leave PATH between the probe and the build. Believe the
    build: an unregistered tier refuses, a half-built one would raise on first
    use instead."""
    import maistro.sandbox.backends.bubblewrap as bwrap_module

    def _refuse(*_args: object, **_kwargs: object) -> None:
        raise BubblewrapUnavailableError("gone")

    monkeypatch.setattr(bwrap_module, "BubblewrapSandboxBackend", _refuse)

    selector = build_selector(capabilities=_caps("bubblewrap"))

    assert selector.available_tiers == []


def test_vm_detection_and_construction_can_disagree_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Same contract as the bubblewrap half: the probe says Tier 1 is present,
    the constructor finds the runtime gone, and the selector is assembled
    without the vm tier instead of raising through detection."""
    import logging

    import maistro.sandbox.backends.kata as kata_module

    def _refuse(*_args: object, **_kwargs: object) -> None:
        raise KataUnavailableError("runtime vanished between probe and build")

    monkeypatch.setattr(kata_module, "KataSandboxBackend", _refuse)

    with caplog.at_level(logging.WARNING, logger="maistro.sandbox.wiring"):
        selector = build_selector(capabilities=_caps("vm"))

    assert "vm" not in selector.available_tiers
    assert any("tier=vm" in record.message for record in caplog.records)


# --- the Tier-1 probe's own failure reporting ---------------------------------


def test_the_vm_probe_reports_a_docker_probe_failure_as_tier_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A docker that hangs or dies during the runtime probe is Tier 1 absent
    with a reason — never an abort of detection (#1328 contract)."""
    import subprocess

    import maistro.sandbox.detect as detect_module

    monkeypatch.setattr(detect_module, "_kvm_usable", lambda: (True, ""))
    monkeypatch.setattr(detect_module, "_which", lambda name: f"/usr/bin/{name}")

    def _explode(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="docker", timeout=2)

    monkeypatch.setattr(subprocess, "run", _explode)

    ok, note = detect_module._probe_vm(SandboxConfig())

    assert ok is False
    assert "Kata Docker runtime probe failed" in note


def test_the_vm_probe_refuses_a_docker_without_kata_runtimes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Docker alone is not Tier 1: the daemon must actually list a Kata
    runtime, or the probe names the gap instead of claiming hardware VMs."""
    import subprocess

    import maistro.sandbox.detect as detect_module

    monkeypatch.setattr(detect_module, "_kvm_usable", lambda: (True, ""))
    monkeypatch.setattr(detect_module, "_which", lambda name: f"/usr/bin/{name}")
    completed = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=b'{"runtimes": {"runc": {}}}', stderr=b""
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed)

    ok, note = detect_module._probe_vm(SandboxConfig())

    assert ok is False
    assert "do not include Kata" in note


def test_the_vm_probe_refuses_a_non_kata_vmm_without_the_supported_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """KVM plus a VMM that is not the shipped Kata profile is still not Tier 1.
    firecracker/cloud-hypervisor/qemu are detected only as operator
    diagnostics; claiming hardware virtualization without the supported
    kata-runtime + docker deployment profile would promise a boundary the
    selector cannot actually launch (#76 support matrix) — so the probe fails
    closed and names the missing pieces."""
    import maistro.sandbox.detect as detect_module

    monkeypatch.setattr(detect_module, "_kvm_usable", lambda: (True, ""))
    monkeypatch.setattr(
        detect_module,
        "_which",
        lambda name: None if name == detect_module.KATA_RUNTIME_BINARY else f"/usr/bin/{name}",
    )

    ok, note = detect_module._probe_vm(SandboxConfig())

    assert ok is False
    assert "kata-runtime and docker on PATH" in note


def test_the_vm_probe_refuses_a_docker_daemon_that_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """kata-runtime and docker on PATH is still not Tier 1 when the docker
    daemon itself will not answer `docker info`: the probe reads the failed
    runtime survey as absent-with-reason instead of claiming the tier."""
    import subprocess

    import maistro.sandbox.detect as detect_module

    monkeypatch.setattr(detect_module, "_kvm_usable", lambda: (True, ""))
    monkeypatch.setattr(detect_module, "_which", lambda name: f"/usr/bin/{name}")
    completed = subprocess.CompletedProcess(
        args=[], returncode=1, stdout=b"", stderr=b"Cannot connect to the Docker daemon"
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: completed)

    ok, note = detect_module._probe_vm(SandboxConfig())

    assert ok is False
    assert "docker daemon is unavailable" in note


# --- the backend's security content: its flags --------------------------------


def _backend(tmp_path: Path) -> BubblewrapSandboxBackend:
    return BubblewrapSandboxBackend(root=tmp_path, bwrap="/usr/bin/bwrap")


def test_the_sandbox_is_unshared_capability_dropped_and_detached(tmp_path: Path) -> None:
    """Asserted as flags rather than behaviour so they are verified on hosts
    without bubblewrap too — which is where they would otherwise rot."""
    argv = _backend(tmp_path).build_argv(SandboxConfig(), tmp_path, ["true"])

    assert "--unshare-all" in argv
    assert "--die-with-parent" in argv
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    # Without a fresh session the sandboxed process keeps the caller's
    # controlling terminal and can push characters back into it with TIOCSTI,
    # which is an escape from a sandbox that otherwise looks airtight.
    assert "--new-session" in argv


def test_read_paths_are_mounted_read_only(tmp_path: Path) -> None:
    """A `filesystem.read` profile's paths arrive as `--ro-bind` mounts: the
    workload reads the host files in place and cannot write them."""
    argv = _backend(tmp_path).build_argv(
        SandboxConfig(read_paths=["/srv/exports"]), tmp_path, ["true"]
    )

    assert "--ro-bind" in argv
    ro_binds = [(argv[i + 1], argv[i + 2]) for i, a in enumerate(argv) if a == "--ro-bind"]
    assert ("/srv/exports", "/srv/exports") in ro_binds


def test_a_bare_network_boolean_does_not_grant_egress(tmp_path: Path) -> None:
    """`network=True` used to be the whole story. It is not any more (#77):
    egress comes from an explicit `EgressGrant` carrying a reason, so a config
    that merely says "network" gets none."""
    with pytest.raises(ValueError, match="network is unsupported"):
        SandboxConfig(network=True)


def test_an_explicit_host_grant_is_what_shares_the_network(tmp_path: Path) -> None:
    backend = _backend(tmp_path)
    granted = SandboxConfig(
        egress=EgressGrant(mode=EgressMode.HOST, reason="first-party tool needs egress")
    )

    assert "--share-net" in backend.build_argv(granted, tmp_path, ["true"])
    assert "--share-net" not in backend.build_argv(SandboxConfig(), tmp_path, ["true"])


def test_the_environment_is_cleared_rather_than_inherited(tmp_path: Path) -> None:
    """An inherited environment carries the host's credentials into the
    sandbox, which is #78's whole subject and free to get right here."""
    argv = _backend(tmp_path).build_argv(SandboxConfig(env={"SAFE": "1"}), tmp_path, ["true"])

    assert "--clearenv" in argv
    assert argv[argv.index("--setenv") + 1 : argv.index("--setenv") + 3] == ["SAFE", "1"]


def test_the_only_writable_surface_is_the_sandbox_workdir(tmp_path: Path) -> None:
    argv = _backend(tmp_path).build_argv(SandboxConfig(), tmp_path, ["true"])

    binds = [argv[i + 1] for i, token in enumerate(argv) if token == "--bind"]
    assert binds == [str(tmp_path)]
    assert "--ro-bind" in argv


def test_a_backend_refuses_to_exist_where_it_cannot_isolate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Constructing anyway would produce an object that looks like a sandbox
    and is not one."""
    monkeypatch.setattr(shutil, "which", lambda _binary: None)

    with pytest.raises(BubblewrapUnavailableError, match="refusing"):
        BubblewrapSandboxBackend()


# --- file transfer cannot be used to reach the host ---------------------------


async def test_writing_outside_the_sandbox_root_is_refused(tmp_path: Path) -> None:
    """These run on the host side — they are how work gets in and results come
    out — so an unchecked path is a host write with no sandbox involved."""
    backend = _backend(tmp_path)
    instance = await backend.spawn(config=SandboxConfig())

    for escape in ("../escaped", "/work/../../escaped", "/etc/passwd"):
        with pytest.raises(ValueError, match="sandbox"):
            await backend.write_file(instance, escape, b"x")

    await backend.destroy(instance)


async def test_files_round_trip_through_the_sandbox_workdir(tmp_path: Path) -> None:
    backend = _backend(tmp_path)
    instance = await backend.spawn(config=SandboxConfig())

    await backend.write_file(instance, "/work/in.txt", b"payload")

    assert await backend.read_file(instance, "in.txt") == b"payload"
    await backend.destroy(instance)


async def test_destroy_is_idempotent_and_removes_the_workdir(tmp_path: Path) -> None:
    backend = _backend(tmp_path)
    instance = await backend.spawn(config=SandboxConfig())
    workdir = Path(instance.metadata["workdir"])
    assert workdir.exists()

    await backend.destroy(instance)
    await backend.destroy(instance)

    assert not workdir.exists()


async def test_a_destroyed_sandbox_cannot_be_used(tmp_path: Path) -> None:
    backend = _backend(tmp_path)
    instance = await backend.spawn(config=SandboxConfig())
    await backend.destroy(instance)

    with pytest.raises(KeyError):
        await backend.read_file(instance, "in.txt")


# --- and then, where the kernel is available, that it really isolates ---------


@requires_bwrap
async def test_a_real_sandbox_executes_and_reports_its_result(tmp_path: Path) -> None:
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig())

    result = await backend.exec(instance, ["/bin/sh", "-c", "echo hello"], timeout_s=30)

    assert result.exit_code == 0
    assert result.stdout.strip() == "hello"
    await backend.destroy(instance)


@requires_bwrap
async def test_a_real_sandbox_cannot_see_the_host_filesystem(tmp_path: Path) -> None:
    """The claim the flags are for, checked against the kernel rather than
    against the argv."""
    secret = tmp_path / "host-secret"
    secret.write_text("do not read me")
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig())

    result = await backend.exec(instance, ["/bin/cat", str(secret)], timeout_s=30)

    assert result.exit_code != 0
    assert "do not read me" not in result.stdout
    await backend.destroy(instance)


@requires_bwrap
async def test_a_real_sandbox_bounds_simultaneous_stdout_and_stderr(tmp_path: Path) -> None:
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(
        config=SandboxConfig(max_stdout_bytes=1024, max_stderr_bytes=1024)
    )

    result = await backend.exec(
        instance,
        [
            "/bin/sh",
            "-c",
            "while :; do printf 'o%.0s' $(seq 1 4096); printf 'e%.0s' $(seq 1 4096) >&2; done",
        ],
        timeout_s=5,
    )

    assert result.exit_code == 125
    assert result.output_limit_exceeded
    assert result.stdout_truncated or result.stderr_truncated
    assert result.stdout_bytes_retained <= 1024
    assert result.stderr_bytes_retained <= 1024
    await backend.destroy(instance)


@requires_bwrap
async def test_a_real_sandbox_times_out_rather_than_running_forever(tmp_path: Path) -> None:
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig())

    result = await backend.exec(instance, ["/bin/sleep", "30"], timeout_s=1)

    assert result.timed_out
    assert result.exit_code == 124
    await backend.destroy(instance)


@requires_bwrap
async def test_a_real_sandbox_has_no_network_by_default(tmp_path: Path) -> None:
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig(network=False))

    result = await backend.exec(
        instance,
        ["/bin/sh", "-c", "cat /proc/net/dev"],
        timeout_s=30,
    )

    # An unshared network namespace has loopback and nothing else.
    interfaces = [line.split(":")[0].strip() for line in result.stdout.splitlines() if ":" in line]
    assert [name for name in interfaces if name and name != "lo"] == []
    await backend.destroy(instance)


@requires_bwrap
def test_a_host_that_can_isolate_reports_the_bubblewrap_tier() -> None:
    assert detect_host_capabilities().supports("bubblewrap")


def test_a_policy_asking_for_a_tier_nobody_registered_is_refused() -> None:
    selector = SandboxSelector()
    selector.register("fake", FakeSandboxBackend())
    policy = WorkloadPolicy(min_tier="gvisor", reason="unattended floor")

    with pytest.raises(NoSuitableBackendError, match="gvisor"):
        selector.select(policy)


def test_a_present_binary_that_cannot_isolate_is_not_a_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gap a `which` check leaves, and it is not theoretical.

    On a host restricting unprivileged user namespaces — Ubuntu 24.04 with
    `kernel.apparmor_restrict_unprivileged_userns=1`, which is what GitHub's
    runners ship — `bwrap` is installed and `--unshare-all` fails at
    `loopback: Failed RTM_NEWADDR: Operation not permitted`. Reporting Tier 3
    from the binary's existence puts a workload on a boundary that cannot be
    built, and the failure lands at spawn: after the policy check that existed
    to prevent exactly that.
    """
    import subprocess

    from maistro.sandbox import detect

    monkeypatch.setattr(detect, "_which", lambda binary: "/usr/bin/bwrap")
    monkeypatch.setattr(
        detect.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout=b"",
            stderr=b"bwrap: loopback: Failed RTM_NEWADDR: Operation not permitted\n",
        ),
    )

    caps = detect.detect_host_capabilities()

    assert not caps.supports("bubblewrap")
    assert "RTM_NEWADDR" in caps.notes["bubblewrap"]


def test_a_probe_that_cannot_run_at_all_is_not_a_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A probe that raises must read as "no", not propagate out of startup."""
    from maistro.sandbox import detect

    def _boom(*_args: object, **_kwargs: object) -> None:
        raise OSError("no exec")

    monkeypatch.setattr(detect, "_which", lambda binary: "/usr/bin/bwrap")
    monkeypatch.setattr(detect.subprocess, "run", _boom)

    caps = detect.detect_host_capabilities()

    assert not caps.supports("bubblewrap")
    assert "could not run" in caps.notes["bubblewrap"]


# --- the probe evidences Tier 3 under the budgets spawn enforces (#1235) ------


def test_the_probe_runs_bwrap_under_the_spawn_budgets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The defect this closes: the probe ran un-budgeted while `exec` pinned
    `resource_limits` onto `bwrap` itself between fork and exec. On a host
    whose UID task count already exceeded the `RLIMIT_NPROC` budget the probe
    said Tier 3 and every spawn failed with EAGAIN at namespace clone. The
    probe must not pass a test the sandbox will fail."""
    import subprocess

    from maistro.sandbox import detect
    from maistro.sandbox.backends.bubblewrap import resource_limits

    calls: list[tuple[object, dict[str, object]]] = []

    def _fake_run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        calls.append((args[0], kwargs))
        assert "preexec_fn" not in kwargs
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(detect.subprocess, "run", _fake_run)
    assert detect._bubblewrap_isolates("/usr/bin/bwrap", SandboxConfig())[0]
    argv = calls[0][0]
    assert isinstance(argv, list)
    limits = resource_limits(SandboxConfig())
    assert all(str(soft) in argv for soft, _hard in limits.values())


def test_limits_use_a_single_thread_safe_execing_helper() -> None:
    """The async backend must not use Python's unsafe ``preexec_fn`` hook."""
    import resource
    import sys

    from maistro.sandbox.backends.bubblewrap import limited_argv

    argv = limited_argv({resource.RLIMIT_NOFILE: (64, 128)}, ["bwrap", "true"])
    assert argv[0] == sys.executable
    assert argv[1:3] == ["-m", "maistro.sandbox.backends._rlimit_exec"]
    assert argv[3:6] == [str(resource.RLIMIT_NOFILE), "64", "128"]
    assert argv[-3:] == ["--", "bwrap", "true"]


def test_the_execing_helper_hands_default_signal_dispositions_to_the_sandbox() -> None:
    """The helper ``execvp``s in place, so a signal CPython sets to ignore at
    startup is inherited by ``bwrap`` and by every workload process inside the
    sandbox. ``SIGXFSZ`` is the one that bites (#80): ignored, a write past
    ``RLIMIT_FSIZE`` returns ``EFBIG`` instead of killing the process, so the
    file-size ceiling's kernel-stop proof never arrives -- the process exits 1
    on its own terms. The helper restores exactly the signals ``subprocess``
    restores in a forked child (``restore_signals``)."""
    import subprocess

    from maistro.sandbox.backends.bubblewrap import limited_argv

    if not Path("/bin/sh").exists() or not Path("/proc/self/status").exists():
        pytest.skip("no /bin/sh or /proc to read signal dispositions from")

    completed = subprocess.run(
        limited_argv({}, ["/bin/sh", "-c", 'grep -E "^SigIgn" /proc/self/status']),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    # `SigIgn:` is a hex bitmask; bit N-1 is signal N.
    ignored_mask = int(completed.stdout.split()[1], 16)
    for name in ("SIGPIPE", "SIGXFSZ"):
        signum = getattr(signal, name, None)
        if signum is None:  # pragma: no cover - platform without the signal
            continue
        assert ignored_mask & (1 << (signum - 1)) == 0, (
            f"{name} stayed ignored across the execing helper; the sandbox would "
            "inherit a disposition the host interpreter set"
        )


def test_an_eagain_namespace_failure_is_reported_as_an_absent_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The deterministic form of the #1235 reproduction, unitized: under the
    enforced budgets `bwrap` fails at clone with EAGAIN, and that must read
    as "Tier 3 absent, here is the stderr" -- not as a spawn-time surprise
    after the policy check believed it had a boundary."""
    import subprocess

    from maistro.sandbox import detect

    monkeypatch.setattr(detect, "_which", lambda binary: "/usr/bin/bwrap")
    monkeypatch.setattr(
        detect.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess(
            args=[],
            returncode=1,
            stdout=b"",
            stderr=b"bwrap: Creating new namespace failed: Resource temporarily unavailable\n",
        ),
    )

    caps = detect.detect_host_capabilities()

    assert not caps.supports("bubblewrap")
    assert "Resource temporarily unavailable" in caps.notes["bubblewrap"]


def test_the_probe_applies_the_configured_budgets_not_the_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The disagreement the review caught (#1328): `SandboxConfig()` defaults
    let the probe budget itself at `max_processes=128`, so on a host whose UID
    task count fits that but not a configured `max_processes=1`, detection
    evidenced Tier 3 the workload could not reproduce -- EAGAIN at spawn, after
    the policy check. A caller that knows the config execution will run under
    must be able to hand it to detection, and the probe must budget itself
    with exactly those limits."""
    import subprocess

    from maistro.sandbox import detect
    from maistro.sandbox.backends.bubblewrap import resource_limits

    tight = SandboxConfig(memory_mb=16, cpu_cores=0.1, max_processes=1)
    captured: list[list[str]] = []

    def _fake_run(*args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        captured.append(args[0])
        return subprocess.CompletedProcess(args=[], returncode=0, stdout=b"", stderr=b"")

    monkeypatch.setattr(detect.subprocess, "run", _fake_run)
    assert detect._bubblewrap_isolates("/usr/bin/bwrap", tight)[0]
    argv = captured[0]
    assert all(str(soft) in argv for soft, _hard in resource_limits(tight).values())
    assert str(next(iter(resource_limits(SandboxConfig()).values()))[0]) not in argv


def test_an_unsupported_preexec_hook_reads_as_absent_not_an_abort(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The subinterpreter case the review caught (#1328): CPython raises
    `RuntimeError: preexec_fn not supported within subinterpreters` out of
    `subprocess` before bwrap ever starts -- an embedded server worker is the
    realistic host. A handler catching only OSError/SubprocessError let that
    propagate out of `detect_host_capabilities` and abort selector
    construction, instead of reporting Tier 3 absent with the reason the way
    ADR-093's evidence contract requires."""
    from maistro.sandbox import detect

    def _no_subinterpreter_support(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("preexec_fn not supported within subinterpreters")

    monkeypatch.setattr(detect, "_which", lambda binary: "/usr/bin/bwrap")
    monkeypatch.setattr(detect.subprocess, "run", _no_subinterpreter_support)

    caps = detect.detect_host_capabilities()

    assert not caps.supports("bubblewrap")
    assert "could not run" in caps.notes["bubblewrap"]
    assert "subinterpreters" in caps.notes["bubblewrap"]


# --- the operator entry point -------------------------------------------------


def _cli(*args: str) -> str:
    from typer.testing import CliRunner

    from maistro.cli import app

    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output


def test_an_operator_can_read_what_this_host_provides() -> None:
    """The operational half of the support matrix. That page says what each
    tier requires; this answers which one *this* machine gives you."""
    output = _cli("sandbox", "status")

    assert "strongest available tier" in output
    for tier in ("vm", "gvisor", "bubblewrap"):
        assert tier in output


def test_the_report_says_why_a_tier_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    """A host where `bwrap` is installed but user namespaces are restricted
    looks identical from outside to one where it is absent. The difference is
    the note, and before this command there was no way to read it short of
    importing the library."""
    from maistro.sandbox import detect

    monkeypatch.setattr(
        detect,
        "detect_host_capabilities",
        lambda: HostCapabilities(tiers=(), notes={"bubblewrap": "RTM_NEWADDR refused"}),
    )
    import maistro.cli._sandbox as sandbox_cli

    monkeypatch.setattr(
        sandbox_cli,
        "detect_host_capabilities",
        lambda: HostCapabilities(tiers=(), notes={"bubblewrap": "RTM_NEWADDR refused"}),
    )

    output = _cli("sandbox", "status")

    assert "RTM_NEWADDR refused" in output
    assert "No sandbox backend is available" in output


# --- the execing helper's own contract, unitized in-process --------------------
#
# The helper runs as `python -m maistro.sandbox.backends._rlimit_exec` in the
# sandbox child, so a subprocess-running suite never executes its body in the
# measured process. These drive `main()` directly (with execvp stubbed at the
# last moment) so its argument contract is pinned where CI can see it.


def _rlimit_main(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int:
    import sys

    from maistro.sandbox.backends import _rlimit_exec

    monkeypatch.setattr(sys, "argv", ["_rlimit_exec", *argv])
    return _rlimit_exec.main()


def test_the_execing_helper_rejects_a_commandless_invocation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _rlimit_main(monkeypatch) == 2
    assert "usage:" in capsys.readouterr().err


def test_the_execing_helper_requires_the_triple_separator(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import resource

    which = str(resource.RLIMIT_NOFILE)
    assert _rlimit_main(monkeypatch, which, "64", "128") == 2
    assert "missing command separator" in capsys.readouterr().err

    assert _rlimit_main(monkeypatch, which, "64", "128", "--") == 2
    assert "missing command" in capsys.readouterr().err

    assert _rlimit_main(monkeypatch, which, "64", "128", "8", "--", "true") == 2
    assert "must be triples" in capsys.readouterr().err


def test_the_execing_helper_sets_limits_then_execs_the_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The happy path: every triple reaches `setrlimit`, signals are restored
    to their defaults, and control transfers to the command — modelled by an
    ``execvp`` stub that records its arguments and never returns."""
    import resource
    import signal

    from maistro.sandbox.backends import _rlimit_exec

    execed: list[tuple[str, list[str]]] = []

    class _Execed(Exception):
        pass

    def _record_execvp(file: str, args: list[str]) -> None:
        execed.append((file, list(args)))
        raise _Execed

    monkeypatch.setattr(_rlimit_exec.os, "execvp", _record_execvp)
    before = resource.getrlimit(resource.RLIMIT_NOFILE)
    disposition = signal.getsignal(signal.SIGPIPE)
    try:
        with pytest.raises(_Execed):
            _rlimit_main(
                monkeypatch,
                str(resource.RLIMIT_NOFILE),
                str(before[0]),
                str(before[1]),
                "--",
                "/bin/echo",
                "launched",
            )
    finally:
        # The helper restores default dispositions in-process; undo that for
        # the rest of the suite the way the interpreter had them.
        signal.signal(signal.SIGPIPE, disposition if disposition else signal.SIG_DFL)

    assert execed == [("/bin/echo", ["/bin/echo", "launched"])]
    assert resource.getrlimit(resource.RLIMIT_NOFILE) == before
