"""What isolation this host can actually provide (ADR-093, #76).

The selector's fallback ladder is only as honest as the answer to "which tiers
are really here". Until now nothing asked: the only registered backend was the
fake, so `strongest_tier` reported whatever a caller had registered rather than
what the machine could do.

Probes are deliberately cheap and read-only — a binary on `PATH`, a device
node, a sysctl. Detection must be safe to run at startup on every host,
including one where the answer is "nothing", and it must never be the thing
that decides whether a workload is *allowed*: it reports capability, and
`WorkloadPolicy` decides what capability is sufficient.

Nothing here reports a tier it has not evidenced. A probe that cannot tell
returns absent, because the failure mode this exists to prevent is a host
claiming a containment boundary it does not have.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from maistro.sandbox.policy import _TIER_ORDER, IsolationTier
from maistro.sandbox.protocol import SandboxConfig

logger = logging.getLogger("maistro.sandbox.detect")

#: Device node that makes hardware virtualization (Tier 1) possible at all.
KVM_DEVICE = "/dev/kvm"

#: The shipped Tier-1 backend is Kata through Docker's OCI runtime. Other VMM
#: binaries are intentionally detected only as useful operator diagnostics;
#: they are not enough to claim this protocol can launch a workload.
KATA_RUNTIME_BINARY = "kata-runtime"
VMM_BINARIES = (KATA_RUNTIME_BINARY, "firecracker", "cloud-hypervisor", "qemu-system-x86_64")

#: Tier-2: gVisor's runtime binary. Its user-space kernel is what removes the
#: host kernel from the direct syscall path.
GVISOR_BINARY = "runsc"

#: Tier-3: the OS-sandbox binary this repository supports.
BUBBLEWRAP_BINARY = "bwrap"


@dataclass(frozen=True)
class HostCapabilities:
    """What the host evidenced, and why anything missing is missing."""

    tiers: tuple[IsolationTier, ...]
    notes: dict[IsolationTier, str]

    @property
    def strongest(self) -> IsolationTier | None:
        for tier in _TIER_ORDER:
            if tier in self.tiers:
                return tier
        return None

    def supports(self, tier: IsolationTier) -> bool:
        return tier in self.tiers


def _kvm_usable() -> tuple[bool, str]:
    """KVM needs to exist *and* be openable by this process.

    Present-but-unopenable is the interesting case and the reason this does
    more than `Path.exists()`: `/dev/kvm` is routinely visible inside a
    container that has no access to it, and a host that reports Tier 1 on the
    strength of a device node it cannot open would fail at spawn time — after
    the policy check that was supposed to prevent exactly that.
    """
    device = Path(KVM_DEVICE)
    if not device.exists():
        return False, f"{KVM_DEVICE} is absent; no hardware virtualization"
    if not os.access(KVM_DEVICE, os.R_OK | os.W_OK):
        return False, f"{KVM_DEVICE} exists but is not readable/writable by this process"
    return True, ""


def _which(binary: str) -> str | None:
    return shutil.which(binary)


#: How long the bubblewrap functional probe may take. It spawns `true` in a
#: fresh namespace; a second is generous and bounds startup on a wedged host.
PROBE_TIMEOUT_S = 5


def _bubblewrap_isolates(
    bwrap: str,
    config: SandboxConfig,
) -> tuple[bool, str]:
    """Whether `bwrap` can build the namespace this backend needs, here.

    A `which` check is not enough, and the gap is not theoretical: on a host
    that restricts unprivileged user namespaces -- Ubuntu 24.04 with
    `kernel.apparmor_restrict_unprivileged_userns=1`, which is what GitHub's
    runners ship -- the binary is present and `--unshare-all` fails at
    `loopback: Failed RTM_NEWADDR: Operation not permitted`. Reporting Tier 3
    from the binary's existence would put a workload on a boundary that cannot
    be built, and the failure would arrive at spawn: after the policy check
    that exists to prevent exactly that.

    So the probe runs the same unshares the backend runs. What it proves is
    narrow and deliberate -- that the namespace can be created, not that it
    contains anything -- because that is the part hosts actually differ on.

    It runs under the same rlimits `exec` pins onto `bwrap` (#1235):
    `resource_limits` lands on the bwrap process itself between fork and
    exec, and on a host whose UID task count already exceeds the
    `RLIMIT_NPROC` budget the namespace clone fails there with EAGAIN. A
    probe that ran un-budgeted would evidence a tier the spawn cannot
    reproduce -- the exact claim-a-boundary-you-cannot-build failure this
    probe exists to prevent.

    The budgets are `config`'s, not a hard-coded default's: a host can sit
    under the `max_processes=128` default while a workload configured
    `max_processes=1` cannot reproduce the probe's namespace (#1328). A
    survey caller with no config in mind passes the `SandboxConfig()`
    defaults; a caller that knows the config execution will run under passes
    that, and the probe answers for *it*.

    Every way the probe itself cannot run -- including a `RuntimeError` from
    the process launcher before bwrap ever starts (#1328) -- reads as Tier 3
    absent with the reason, never as an abort of detection.
    """
    truth = shutil.which("true")
    if truth is None:  # pragma: no cover - a host without coreutils
        return False, "no 'true' binary to probe with"

    argv = [
        bwrap,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",  # nosec B108 — mount point inside the probe sandbox, not a host path
    ]
    for path in ("/usr", "/bin", "/lib", "/lib64"):
        if Path(path).exists():
            argv += ["--ro-bind", path, path]
    argv += ["--", truth]

    # Imported here rather than at module level: the backend imports this
    # module's `BUBBLEWRAP_BINARY`, so a module-level edge would be a cycle.
    from maistro.sandbox.backends.bubblewrap import limited_argv, resource_limits

    # The budgets spawn will enforce for *this* config, so the probe's "yes"
    # is one the sandbox can reproduce under the config it was asked about.
    # Nothing else about the probe changes: still fixed argv, no shell, no
    # user input, still bounded by the wall-clock timeout.
    try:
        completed = subprocess.run(  # nosec B603 — fixed argv, no shell, no user input
            limited_argv(resource_limits(config), argv),
            capture_output=True,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        # A launcher RuntimeError is not exotic in an embedded server worker;
        # reporting it as absent-with-reason is the contract. Propagating would
        # abort detection and the
        # selector construction that asked the question (#1328).
        return False, f"bubblewrap probe could not run: {exc}"

    if completed.returncode == 0:
        return True, ""
    detail = completed.stderr.decode(errors="replace").strip().splitlines()
    return (
        False,
        f"bubblewrap cannot build an isolated namespace here: {detail[-1] if detail else completed.returncode}",
    )


def _kata_runtime_evidence(docker: str) -> tuple[bool, str]:
    """Whether the daemon actually lists a Kata runtime, with the reason.

    The profile's binaries being on PATH is not the tier: the daemon must be
    reachable and its configured runtimes must include Kata, or the probe
    names the gap instead of claiming hardware VMs.
    """
    try:
        completed = subprocess.run(
            [docker, "info", "--format", "{{json .Runtimes}}"],
            capture_output=True,
            timeout=PROBE_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        # Same contract as the bubblewrap probe: a launcher that cannot run —
        # including a RuntimeError from process construction in an embedded
        # interpreter (#1328) — reads as Tier 1 absent with the reason, never
        # as an abort of the detection or the selector construction that
        # asked the question.
        return False, f"Kata Docker runtime probe failed: {exc}"
    if completed.returncode != 0:
        return False, "Kata Docker runtime probe failed; docker daemon is unavailable"
    runtimes = completed.stdout.decode(errors="replace").lower()
    if "kata" not in runtimes:
        return False, "docker is available but its configured runtimes do not include Kata"
    return True, ""


def _probe_vm(_config: SandboxConfig) -> tuple[bool, str]:
    """Tier 1 needs usable KVM and the shipped Kata deployment profile.

    The device check answers what *this process* can open. The Kata
    deployment's guest is spawned by the daemon's own (typically root)
    runtime shim, not by this process — so when every static profile piece
    is in place and only the device is unopenable by us, the tier is
    evidenced the same way the bubblewrap probe evidences Tier 3: by an
    actual spawn (``_probe_kata_daemon_spawn``). A `which`-style answer
    would deny a boundary the daemon can build, the mirror image of the
    claim-a-boundary-you-cannot-build failure this module exists to
    prevent.
    """
    kvm_ok, kvm_note = _kvm_usable()
    kata = _which(KATA_RUNTIME_BINARY)
    docker = _which("docker")
    if kata is None or docker is None:
        if not kvm_ok:
            return False, kvm_note
        if next((name for name in VMM_BINARIES if _which(name)), None) is None:
            return (
                False,
                f"{KVM_DEVICE} is usable but no VMM found on PATH ({', '.join(VMM_BINARIES)})",
            )
        return False, (
            f"{KVM_DEVICE} is usable but the supported Kata profile requires "
            "kata-runtime and docker on PATH"
        )
    profile_ok, profile_note = _kata_runtime_evidence(docker)
    if not profile_ok:
        return False, profile_note
    if kvm_ok:
        return True, ""
    # The static profile is in place but this process cannot open the device
    # itself; the daemon (root) may still drive it. Evidence the tier by an
    # actual daemon-mediated spawn, or return absent with the daemon's own
    # reason.
    return _probe_kata_daemon_spawn(docker)


#: Probe images for the daemon-mediated Kata spawn, tried in order, with the
#: command each is known to exit 0 with (an empty tuple runs the image's own
#: default entrypoint). Only LOCALLY PRESENT images are used — detection never
#: pulls, on the same principle that keeps it safe to run at startup.
KATA_PROBE_IMAGES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("python:3.12-slim", ("python3", "-c", "pass")),
    ("hello-world", ()),
)

#: Kata's cold start is a full guest boot; the spawn probe bounds it well
#: above the seconds a healthy kata+KVM host needs, so a wedged runtime reads
#: as absent instead of hanging detection.
KATA_SPAWN_PROBE_TIMEOUT_S = 90


def _kata_probe_image_candidates() -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The probe image list, headed by an operator override when one is set.

    ``SANDBOX_KATA_PROBE_IMAGE`` names a locally present image whose default
    entrypoint exits 0 — the override runs it bare, because a generic image
    has no command this module can know exits cleanly.
    """
    override = os.environ.get("SANDBOX_KATA_PROBE_IMAGE", "").strip()
    if override:
        return ((override, ()), *KATA_PROBE_IMAGES)
    return KATA_PROBE_IMAGES


def _probe_kata_daemon_spawn(docker: str) -> tuple[bool, str]:
    """Evidence Tier 1 by launching a real Kata guest through the daemon.

    Every static piece of the profile is already verified by the caller; this
    probe answers the one question the device check cannot: whether the
    daemon, running as its own user, can actually boot a Kata VM on this
    host. It is the strongest evidence a probe can carry — the same spawn the
    backend would later perform — and like every probe here it reports
    absent-with-reason rather than claiming anything it did not see.
    """
    for image, command in _kata_probe_image_candidates():
        try:
            present = subprocess.run(
                [docker, "image", "inspect", image],  # nosec B603 — fixed argv, no shell
                capture_output=True,
                timeout=PROBE_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            return False, f"Kata daemon spawn probe could not inspect images: {exc}"
        if present.returncode != 0:
            continue
        try:
            completed = subprocess.run(
                # nosec B603 — fixed argv, no shell, no user input: the probe
                # image's own exit-0 command under the Kata runtime, network
                # none, removed on exit.
                [
                    docker,
                    "run",
                    "--rm",
                    "--runtime",
                    "kata",
                    "--network",
                    "none",
                    image,
                    *command,
                ],
                capture_output=True,
                timeout=KATA_SPAWN_PROBE_TIMEOUT_S,
                check=False,
            )
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            return False, f"Kata daemon spawn probe could not run: {exc}"
        if completed.returncode == 0:
            return True, ""
        detail = completed.stderr.decode(errors="replace").strip().splitlines()
        reason = detail[-1] if detail else f"exit code {completed.returncode}"
        return False, f"Kata daemon spawn probe failed: {reason}"
    return False, (
        "the Kata deployment profile is present but no probe image is locally "
        "available to evidence a daemon spawn (pull python:3.12-slim or set "
        "SANDBOX_KATA_PROBE_IMAGE)"
    )


def _probe_gvisor(_config: SandboxConfig) -> tuple[bool, str]:
    if _which(GVISOR_BINARY) is None:
        return False, f"{GVISOR_BINARY!r} is not on PATH"
    return True, ""


def _probe_bubblewrap(config: SandboxConfig) -> tuple[bool, str]:
    bwrap = _which(BUBBLEWRAP_BINARY)
    if bwrap is None:
        return False, f"{BUBBLEWRAP_BINARY!r} is not on PATH"
    return _bubblewrap_isolates(bwrap, config)


#: One probe per tier, strongest first. A tier is present only when its probe
#: says so, and absent tiers carry the probe's own reason. Every probe takes
#: the config execution is expected to run under -- Tier 1 and 2 ignore it
#: today; the bubblewrap probe budgets itself with it (#1328).
_PROBES: tuple[tuple[IsolationTier, Callable[[SandboxConfig], tuple[bool, str]]], ...] = (
    ("vm", _probe_vm),
    ("gvisor", _probe_gvisor),
    ("bubblewrap", _probe_bubblewrap),
)


def detect_host_capabilities(config: SandboxConfig | None = None) -> HostCapabilities:
    """Probe the host once and report the tiers it can really provide.

    `config` is the SandboxConfig execution will actually run under. The
    bubblewrap probe budgets itself with it, so a "yes" is reproducible at
    spawn for *that* config -- a host that fits the default
    `max_processes=128` but not a configured `max_processes=1` answers "no"
    with the probe's reason when asked about the tight one (#1328). Omit it
    and the probe uses the `SandboxConfig()` defaults, which is what a
    config-less capability survey wants and what earlier callers got.
    """
    effective = SandboxConfig() if config is None else config
    tiers: list[IsolationTier] = []
    notes: dict[IsolationTier, str] = {}

    for tier, probe in _PROBES:
        available, why = probe(effective)
        if available:
            tiers.append(tier)
        else:
            notes[tier] = why

    capabilities = HostCapabilities(tiers=tuple(tiers), notes=notes)
    logger.info(
        "sandbox_host_capabilities tiers=%s strongest=%s",
        ",".join(capabilities.tiers) or "none",
        capabilities.strongest or "none",
    )
    return capabilities


__all__ = [
    "BUBBLEWRAP_BINARY",
    "GVISOR_BINARY",
    "KATA_PROBE_IMAGES",
    "KATA_RUNTIME_BINARY",
    "KATA_SPAWN_PROBE_TIMEOUT_S",
    "KVM_DEVICE",
    "VMM_BINARIES",
    "HostCapabilities",
    "detect_host_capabilities",
]
