"""What the real backend actually contains, asked of the real kernel (#80).

`test_real_backend.py` asserts which flags `bwrap` is given, because that is
this repository's security content and it can be checked on a machine with no
bubblewrap at all. This file asks the other question: with those flags, what
can a workload inside the sandbox actually reach? Every expectation below was
measured against a live sandbox before it was written down — several of them
corrected a guess.

ADR-093 is explicit that Tier 3 is a guardrail against accidents and
prompt-injection mistakes, **not** a boundary against hostile code: a
user-namespace sandbox still exposes the full host syscall surface, and this
suite does not pretend otherwise. What it establishes is that the guardrail is
real and stays real — that the filesystem, process, device, socket, credential
and privilege surfaces are what the support matrix says, so a regression in the
flags shows up as a failing test rather than as an incident.

Split the same way as its sibling: what is a pure function of the config is
asserted everywhere; what needs a kernel is asserted where a kernel will build
the namespace.
"""

from __future__ import annotations

import asyncio
import os
import resource
from pathlib import Path

import pytest

from maistro.sandbox import SandboxConfig, detect_host_capabilities
from maistro.sandbox.backends.bubblewrap import BubblewrapSandboxBackend, resource_limits

HAS_BWRAP = detect_host_capabilities().supports("bubblewrap")
requires_bwrap = pytest.mark.skipif(
    HAS_BWRAP is False, reason="this host cannot build a bubblewrap sandbox"
)


@pytest.fixture
async def sandbox(tmp_path: Path):
    """A live sandbox, torn down whatever the test does to it."""
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(
        config=SandboxConfig(memory_mb=128, cpu_cores=0.05, timeout_s=20, max_file_mb=8)
    )
    try:
        yield backend, instance
    finally:
        await backend.destroy(instance)


async def run(sandbox, script: str, timeout_s: int = 30):
    backend, instance = sandbox
    return await backend.exec(instance, ["sh", "-c", script], timeout_s=timeout_s)


async def output(sandbox, script: str, timeout_s: int = 30) -> str:
    result = await run(sandbox, script, timeout_s)
    return (result.stdout + result.stderr).strip()


def workdir_of(root: Path, instance) -> Path | None:
    """The sandbox's host directory.

    `mkdtemp` appends its own suffix to the instance id, so `root / id` is a
    path that never exists — and a cleanup test asserting *that* had gone away
    would pass without the backend deleting anything.
    """
    found = list(root.glob(f"{instance.id}-*"))
    assert len(found) < 2, f"more than one workdir for {instance.id}"
    return found[0] if found else None


# --- the budgets, as values ---------------------------------------------------
#
# `memory_mb` and `cpu_cores` were declared on SandboxConfig and applied by
# nothing. A budget the runtime ignores is worse than no budget, because the
# caller believes it has one.


def test_the_declared_memory_budget_becomes_a_real_limit() -> None:
    limits = resource_limits(SandboxConfig(memory_mb=256))

    assert limits[resource.RLIMIT_AS] == (256 * 1024 * 1024,) * 2


def test_cpu_cores_is_a_rate_spent_over_the_timeout() -> None:
    """A quarter core for 120 seconds is 30 CPU-seconds. Reading `cpu_cores`
    as anything else leaves it meaning nothing an rlimit can express."""
    limits = resource_limits(SandboxConfig(cpu_cores=0.25, timeout_s=120))

    assert limits[resource.RLIMIT_CPU][0] == 30 + 2  # the documented grace


def test_a_file_size_ceiling_protects_the_host_disk() -> None:
    """The workdir is a host directory. Without this a workload fills the
    host's filesystem while never leaving its own sandbox."""
    limits = resource_limits(SandboxConfig(max_file_mb=8))

    assert limits[resource.RLIMIT_FSIZE] == (8 * 1024 * 1024,) * 2


def test_a_zero_budget_does_not_become_an_unlimited_one() -> None:
    """`setrlimit(0)` is a legal value that stops the workload dead, and
    arithmetic that produced it from a rounding error would look like a
    tightened limit rather than a broken sandbox."""
    limits = resource_limits(SandboxConfig(memory_mb=0, cpu_cores=0.0, max_file_mb=0))

    assert all(soft > 0 for soft, _hard in limits.values())


# --- resource exhaustion, against the kernel ---------------------------------


@requires_bwrap
async def test_a_memory_hog_is_refused_rather_than_served(sandbox) -> None:
    result = await run(
        sandbox,
        "python3 -c 'b=bytearray(1024*1024*1024)' 2>&1 | grep -c MemoryError",
    )

    assert result.stdout.strip() == "1"


@requires_bwrap
async def test_a_workload_cannot_write_a_file_larger_than_its_ceiling(sandbox) -> None:
    text = await output(sandbox, "dd if=/dev/zero of=/work/big bs=1M count=64 2>&1 | tail -1")

    assert "File size limit exceeded" in text


@requires_bwrap
async def test_a_busy_loop_is_killed_by_the_cpu_budget(sandbox) -> None:
    """Not by the wall-clock timeout — the exec below is given far longer than
    the CPU budget, so a pass here means the kernel stopped it."""
    result = await run(sandbox, "while :; do :; done", timeout_s=30)

    assert result.timed_out is False
    assert result.exit_code != 0


@requires_bwrap
async def test_unbounded_output_cannot_exhaust_the_host(sandbox) -> None:
    """Output exhaustion against the production backend (#1197, #80 conformance).

    The sandbox's CPU/address-space/file budgets do not bound bytes flowing
    into host-owned pipes, so capture itself must: a `yes`-style workload
    flooding both streams at once is terminated at the host-selected limit,
    the retained prefix stays within the per-stream policy, and the result
    reports truncation and the stable overflow exit code instead of pretending
    the strings are the complete output.
    """
    from maistro.sandbox import DEFAULT_OUTPUT_CAPTURE_BYTES

    result = await run(
        sandbox,
        "while :; do printf 'o%.0s' $(seq 1 4096); printf 'e%.0s' $(seq 1 4096) >&2; done",
        timeout_s=10,
    )

    assert result.exit_code == 125  # OUTPUT_LIMIT_EXIT_CODE: host policy, not the workload's
    assert result.output_limit_exceeded is True
    assert result.timed_out is False
    assert result.stdout_truncated or result.stderr_truncated
    assert result.stdout_bytes_retained <= DEFAULT_OUTPUT_CAPTURE_BYTES
    assert result.stderr_bytes_retained <= DEFAULT_OUTPUT_CAPTURE_BYTES


@requires_bwrap
async def test_ordinary_work_still_runs_under_all_of_them(sandbox) -> None:
    """The limits are only worth having if they do not break the sandbox for
    the work it exists to run."""
    result = await run(sandbox, "echo hello")

    assert result.exit_code == 0
    assert result.stdout.strip() == "hello"


# --- filesystem ---------------------------------------------------------------


@requires_bwrap
async def test_the_host_password_file_is_not_there_to_read(sandbox) -> None:
    text = await output(sandbox, "cat /etc/passwd")

    assert "No such file" in text


@requires_bwrap
async def test_host_home_directories_are_absent(sandbox) -> None:
    text = await output(sandbox, "ls /home")

    assert "No such file" in text


@requires_bwrap
async def test_the_runtime_directories_the_sandbox_needs_are_read_only(sandbox) -> None:
    """`/usr` has to be there for an interpreter to exist at all, which is why
    it is bound rather than absent — so the property that matters is that it
    cannot be written."""
    text = await output(sandbox, "touch /usr/escape 2>&1")

    assert "Read-only file system" in text


@requires_bwrap
async def test_the_only_writable_host_path_is_the_workdir(sandbox, tmp_path: Path) -> None:
    """The sandbox's own `/` and `/tmp` are writable tmpfs and vanish with it;
    what must not happen is a write that outlives the sandbox anywhere but
    here."""
    _backend, instance = sandbox
    await run(sandbox, "echo written > /work/proof; echo transient > /escape")

    workdir = workdir_of(tmp_path, instance)
    assert workdir is not None
    assert (workdir / "proof").read_text().strip() == "written"
    assert not (tmp_path / "escape").exists()


@requires_bwrap
async def test_pid_one_is_the_sandbox_not_the_host(sandbox) -> None:
    """`/proc/1/root` is the classic way out of a half-built container."""
    text = await output(sandbox, "ls /proc/1/root/etc/passwd 2>&1")

    assert "No such file" in text


# --- process and namespace ----------------------------------------------------


@requires_bwrap
async def test_the_sandbox_sees_only_its_own_processes(sandbox) -> None:
    count = await output(sandbox, "ls /proc | grep -c '^[0-9]*$'")

    # Its own shell, the `ls`, the pipeline. A host's process table is orders
    # of magnitude larger; the assertion is about the order, not the exact
    # number, which depends on how the shell forks the pipeline.
    assert int(count) < 10


#: Read a file the sandbox must not have, and write to a path it must not own.
_REACH_FOR_THE_HOST = "cat /etc/passwd 2>&1; touch /usr/escape 2>&1"


@requires_bwrap
async def test_a_nested_user_namespace_does_not_reopen_the_host(sandbox) -> None:
    """Nesting a user namespace is how a workload would try to get back the
    capabilities `--cap-drop ALL` took away.

    The assertion is about what the nested namespace can *reach*, not about
    whether the syscall was refused — and that distinction was measured the
    hard way. An earlier version asserted the refusal, which held in a
    privileged container and failed on CI, where an unprivileged runner
    permits the nesting a root container refuses. Whether nesting succeeds is
    a property of the host; whether it reopens the mount namespace is the
    property of this sandbox, and is the same either way. The fallback runs
    the same payload unnested so the assertions hold on both kinds of host.
    """
    text = await output(
        sandbox,
        f"unshare -Ur sh -c '{_REACH_FOR_THE_HOST}' || sh -c '{_REACH_FOR_THE_HOST}'",
    )

    assert "No such file" in text  # /etc/passwd, still absent
    assert "Read-only file system" in text  # /usr, still not writable


@requires_bwrap
async def test_chroot_is_refused(sandbox) -> None:
    text = await output(sandbox, "chroot / /bin/true 2>&1")

    assert "Operation not permitted" in text


@requires_bwrap
async def test_the_workload_cannot_mount_anything(sandbox) -> None:
    """The outcome, not the wording. `mount` says "permission denied" in a
    privileged container and "must be superuser" on an unprivileged runner;
    asserting either one is asserting the host's `util-linux` build."""
    result = await run(sandbox, "mkdir -p /work/m && mount -t tmpfs none /work/m")
    mounts = await output(sandbox, "cat /proc/self/mounts")

    assert result.exit_code != 0
    assert "/work/m" not in mounts


# --- devices ------------------------------------------------------------------


@requires_bwrap
async def test_no_block_device_is_reachable(sandbox) -> None:
    """A visible disk is a filesystem escape that needs no kernel bug."""
    text = await output(sandbox, "ls /dev/sd* /dev/nvme* /dev/vd* /dev/loop* 2>&1")

    assert "No such file" in text
    assert not [line for line in text.splitlines() if not line.startswith("ls:")]


@requires_bwrap
async def test_the_virtualization_device_is_not_exposed(sandbox) -> None:
    result = await run(sandbox, "test -e /dev/kvm")

    assert result.exit_code != 0


@requires_bwrap
async def test_new_devices_cannot_be_created(sandbox) -> None:
    text = await output(sandbox, "mknod /work/disk b 8 0 2>&1")

    assert "Operation not permitted" in text


# --- host sockets -------------------------------------------------------------


@requires_bwrap
async def test_no_host_unix_socket_is_visible(sandbox) -> None:
    """A reachable `docker.sock` or agent socket is root on the host, with no
    exploit required."""
    lines = await output(sandbox, "cat /proc/net/unix 2>/dev/null | wc -l")

    assert int(lines) <= 1  # the header, and nothing else


@requires_bwrap
async def test_the_host_container_socket_is_absent(sandbox) -> None:
    text = await output(sandbox, "ls /var/run/docker.sock /run/docker.sock 2>&1")

    assert "No such file" in text


@requires_bwrap
async def test_no_host_listening_port_is_visible(sandbox) -> None:
    """`/proc/net/tcp` is per network namespace, so an empty one is the
    namespace being real rather than the host having no services."""
    lines = await output(sandbox, "cat /proc/net/tcp 2>/dev/null | wc -l")

    assert int(lines) <= 1


# --- credentials --------------------------------------------------------------


@requires_bwrap
async def test_the_environment_holds_only_what_the_config_put_there(
    tmp_path: Path,
) -> None:
    """`--clearenv` is the flag; this is the consequence. An inherited
    environment is how an API key reaches candidate code without anyone
    passing it."""
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig(env={"GIVEN": "yes"}))
    try:
        result = await backend.exec(instance, ["sh", "-c", "env"], timeout_s=20)
    finally:
        await backend.destroy(instance)

    names = {line.split("=", 1)[0] for line in result.stdout.splitlines() if "=" in line}
    # PWD is set by the shell itself, not inherited.
    assert names <= {"GIVEN", "PWD"}


# --- privilege ----------------------------------------------------------------


@requires_bwrap
async def test_every_capability_is_dropped(sandbox) -> None:
    text = await output(sandbox, "grep CapEff /proc/self/status")

    assert text.split()[-1].strip("0") == ""


@requires_bwrap
async def test_setuid_binaries_are_visible_but_cannot_escalate(sandbox) -> None:
    """`/usr` is bound read-only, so `sudo` and `su` are *there*. What stops
    them is `no_new_privs`, which the kernel applies to the whole subtree — so
    the property to assert is the flag, not the absence of the files."""
    text = await output(sandbox, "grep NoNewPrivs /proc/self/status")

    assert text.split()[-1] == "1"


@requires_bwrap
async def test_the_workload_runs_as_the_caller_not_a_fabricated_root(sandbox) -> None:
    """Identity, measured (#80 privilege surface).

    The sandbox neither drops the workload to a fixed account nor hands it a
    fresh one: uid and gid inside are the caller's own. On a non-root host —
    CI's conformance lane is one — that is exactly the "untrusted work does
    not run as container root" property: the caller is not root, so nothing
    inside can be. On a host that runs as root the honest claim is the one the
    two tests above make — the caller's identity with every capability dropped
    and no-new-privs set — which is also what pins *why* the Kata backend's
    root-in-guest contract is acceptable there: not the uid, the vanished
    capabilities (see test_kata_backend.py's launch pin).

    Asserted as equality with the caller rather than `!= 0` so the test stays
    true on both kinds of host and still fails if a `--user`-style flag ever
    hard-codes an identity the caller did not choose.
    """
    lines = (await output(sandbox, "id -u; id -g")).splitlines()
    assert len(lines) == 2, f"unexpected id output: {lines!r}"
    uid, gid = (int(line) for line in lines)

    assert uid == os.geteuid()
    assert gid == os.getegid()
    if os.geteuid() != 0:
        assert uid != 0


# --- host-side file boundary -------------------------------------------------


@requires_bwrap
async def test_host_side_file_transfer_keeps_symlinked_results_beneath_workdir(
    tmp_path: Path,
) -> None:
    """The real backend's transfer API must not reopen a host escape seam."""
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig())
    outside = tmp_path / "host-secret"
    outside.write_bytes(b"secret")
    workdir = workdir_of(tmp_path, instance)
    assert workdir is not None
    (workdir / "result").symlink_to(outside)

    try:
        with pytest.raises(OSError):
            await backend.write_file(instance, "result", b"overwrite")
        with pytest.raises(OSError):
            await backend.read_file(instance, "result")
    finally:
        await backend.destroy(instance)

    assert outside.read_bytes() == b"secret"


# --- timeout, kill and cleanup ------------------------------------------------


@requires_bwrap
async def test_a_timeout_leaves_nothing_running(tmp_path: Path) -> None:
    """`--die-with-parent` is what makes the kill reach the sandbox rather than
    only `bwrap`. A sandbox that outlived its timeout would still hold the
    workdir the next line deletes."""
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig(timeout_s=1))

    assert workdir_of(tmp_path, instance) is not None

    result = await backend.exec(instance, ["sh", "-c", "sleep 30"], timeout_s=1)
    await backend.destroy(instance)
    await asyncio.sleep(0.2)

    assert result.timed_out is True
    assert workdir_of(tmp_path, instance) is None


def _host_processes_carrying(marker: bytes) -> list[int]:
    """Every live host process whose argv mentions `marker`, regardless of lineage.

    A detached grandchild is re-parented away from us, so a PPID-scoped scan
    is exactly the scan that cannot see it; the only honest probe matches the
    whole process table. Zombies carry no cmdline, so they never match.
    """
    found: list[int] = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as cmdline:
                argv = cmdline.read()
        except (FileNotFoundError, ProcessLookupError, PermissionError):
            continue  # raced with exit, or not ours to read
        if marker in argv:
            found.append(int(entry))
    return found


@requires_bwrap
async def test_a_setsid_grandchild_cannot_outlive_the_timeout(tmp_path: Path) -> None:
    """A workload that forks and calls `setsid()` leaves the process group, so
    the group kill cannot signal it directly. What contains it is the PID
    namespace: `--unshare-all` makes `bwrap` the namespace's init, no syscall
    can leave a PID namespace, and when init dies the kernel SIGKILLs every
    process still inside it. The probe below scans the whole host table for a
    detached grandchild's marker — the scan a session escape would have to beat.
    """
    marker = b"maistro-setsid-probe"
    backend = BubblewrapSandboxBackend(root=tmp_path)
    instance = await backend.spawn(config=SandboxConfig(timeout_s=1))
    script = "/work/maistro-setsid-probe"  # literal argv, visible from the host
    await backend.write_file(instance, script, b"#!/bin/sh\nsleep 30\n")
    # `--fork` is the setsid(1) shape of fork+setsid: the grandchild holds the
    # output pipes from its own new session. The outer shell must NOT exec
    # setsid and must then stay alive: bwrap is the PID namespace's init, so
    # the moment its direct child exits the kernel tears the namespace down
    # and SIGKILLs the grandchild -- an `exec setsid ...` shape "completes"
    # in tens of milliseconds and never reaches the timeout at all. The
    # foreground `sleep` keeps the direct child (and its group, and the
    # pipes) alive so the clock timeout is what terminates the sandbox.
    result = await backend.exec(
        instance,
        ["sh", "-c", f"chmod +x {script} && setsid --fork {script}; sleep 30"],
        timeout_s=1,
    )
    await backend.destroy(instance)

    assert result.timed_out is True
    deadline = asyncio.get_running_loop().time() + 3.0
    while _host_processes_carrying(marker) and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.05)
    assert _host_processes_carrying(marker) == [], "detached grandchild survived the kill"


@requires_bwrap
async def test_the_workdir_is_gone_after_destroy_even_with_files_in_it(sandbox, tmp_path) -> None:
    backend, instance = sandbox
    await run(sandbox, "mkdir -p /work/deep/tree && echo x > /work/deep/tree/file")
    assert workdir_of(tmp_path, instance) is not None

    await backend.destroy(instance)

    assert workdir_of(tmp_path, instance) is None
