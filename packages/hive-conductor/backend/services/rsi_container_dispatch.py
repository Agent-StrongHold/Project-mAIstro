"""Dispatch an HTTP-initiated RSI cleanup run into an ephemeral container (#509).

Why this exists
---------------
#305 made ``POST /v1/rsi/runs`` fail closed because the in-process loop runs
candidate-authored code as the Conductor process: ``python -m pytest`` over a
candidate-edited tree imports that tree's conftest, test modules and declared
plugins, so an argument vector is not an isolation boundary.

The fix is not a wider attestation of the same in-process loop — it is a
different execution model. ``tools/run_rsi_isolated.sh`` already runs the WHOLE
loop (agent, git, tests, coverage, fitness) inside an ephemeral container; this
module gives the Conductor a way to do the same over HTTP, so the RSI page's
Start button works again without the API becoming a host-execution primitive.

What the Conductor process does here
------------------------------------
It builds one ``docker run`` invocation as an argument vector — no shell on the
host, and (via ``--test-argv``) no shell inside the container either — and then
only observes: it polls the report directory the container writes, relays the
container's exit code, and stops the container on cancellation. Every byte of
candidate-authored code executes inside the container.

Trust decisions this module makes explicit
------------------------------------------
* **Where the container runs.** Here, on whatever Docker endpoint this process
  can reach. Reaching a Docker socket is root-equivalent on its host, so
  ``backend_available()`` is the deployment's trust decision made visible: with
  no Docker CLI, no reachable daemon, or no runner image, the backend does not
  attest and ``require_isolation()`` refuses the run. Nothing here widens what
  counts as attested — the probe answers exactly "can this process launch the
  contained loop", not "is docker installed somewhere".
* **How reports come back.** The wrapper mounts ``REPORT_DIR`` outside the
  edited workspace so the agent cannot see or touch it. Same shape here: the
  report directory lives on the host under the server's own working root,
  derived from the run id (never named by the caller — the route refuses
  caller-supplied output directories), and is mounted read-write at
  ``/run/reports`` while the repository is mounted READ-ONLY at ``/target``.
  The loop clones its target and never writes to it (``local_loop``:
  "Local clone — never touches the source repo's branches or working tree"),
  so the read-only mount costs nothing and closes the last host-write path.
  ``/workspace`` is deliberately left to the image: that is where the baked
  toolchain and virtualenv live, and mounting a foreign repo over it would
  hide both.
* **How a run is cancelled.** ``stop_container`` is a bounded ``docker stop`` —
  a different operation from cancelling an asyncio task, with a different
  failure mode (the stop can time out; the monitor thread then reaps the
  container's exit code when it finally exits).
* **Whether the run outlives the Conductor process.** It can, and this module
  does not pretend otherwise: the container is labeled with its run id, is
  bounded by its own cycle count, and removes itself (``--rm``) when it exits.
  Runs recorded in the Conductor's memory are still lost on restart, so a
  container from a previous process life is visible only to Docker
  (``docker ps --filter label=maistro.rsi.run-id``). That is a documented
  gap, not a silent one — surfacing it in ``list_runs`` needs durable run
  records, which is its own change.

Isolation posture (ADR-093 reconciliation, epic #552 slice 2)
----------------------------------------------------------
ADR-093's floor for *unattended untrusted code* is Tier 2 (gVisor) or better;
Tier 3 (a hardened shared-kernel container) is "a guardrail against accidents
and prompt-injection mistakes, not a security boundary". This backend now
enforces that floor instead of documenting its way past it: the tier evidence
comes from the canonical substrate (``maistro.sandbox.``
``detect_host_capabilities`` — device node, runtime binaries, and on hosts
where the device is not openable by this process, a real daemon-mediated Kata
spawn probe), the strongest evidenced tier selects the daemon's OCI runtime
(``--runtime kata`` for Tier 1, ``--runtime runsc`` for Tier 2), and a
Tier 3-only host refuses before anything launches. The docker invocation is
confined to this module; the boundary decision is not invented here, only
consumed.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

#: Image that bakes the maistro toolchain (maistro_rsi and its workspace deps)
#: plus the fitness toolchain. Built from ``Dockerfile.rsi-runner``.
DEFAULT_RUNNER_IMAGE = "maistro-rsi-runner:latest"

#: The loop's gateway endpoint inside the compose network. The wrapper joins
#: the gateway's compose network and uses the container name for the same
#: reason: the published port is host-loopback only, and the builders agent
#: rewrites a bare ``litellm`` host to 127.0.0.1.
#
#: http:// is intentional: ``maistro-litellm`` is the gateway's service name
#: on the stack's private compose bridge network -- container to container,
#: never off the host, with no CA that could sign it (same rationale as the
#: LITELLM_* suppressions in docker-compose.yml). Deployments override this
#: via ``rsi_gateway_url``, whose scheme is whatever the operator gives it.
DEFAULT_GATEWAY_URL = "http://maistro-litellm:4000"  # DevSkim: ignore DS137138 until 2027-12-31

#: Resource + capability guardrails, mirroring ``tools/run_rsi_isolated.sh``:
#: caps stripped, no privilege escalation, fork storms bounded. Generous vs
#: the measured sequential peak — a runaway ceiling, not a squeeze.
DEFAULT_MEMORY = "6g"
DEFAULT_CPUS = "4"
DEFAULT_PIDS = "1024"

#: Seconds ``docker stop`` waits for the loop to exit before SIGKILL. The loop
#: checks between cycles, so a graceful stop usually lands quickly; the timeout
#: exists so a wedged container still dies.
STOP_TIMEOUT_S = 20

#: Where the container expects its inputs. Container-side paths, fixed: the
#: host paths that feed them are derived server-side. The /tmp literal is a
#: path INSIDE the ephemeral runner container (its own writable layer, gone
#: with the ``--rm`` container) — no host temp file is ever addressed here.
REPO_MOUNT_TARGET = "/target"
REPORT_MOUNT_TARGET = "/run/reports"
WORK_ROOT_IN_CONTAINER = "/tmp/rsi-work"  # nosec B108 — container-internal work root, never a host path

#: Label put on every dispatched container, so an operator (or a future
#: durable run store) can find the containers this backend started.
RUN_ID_LABEL = "maistro.rsi.run-id"

#: Bounds on the untrusted checkpoint channel the container writes and this
#: process parses (`poll_reports`). A checkpoint is a handful of integers;
#: anything bigger is not a checkpoint, and 64 is far above the number of
#: files a real run's report dir accumulates between polls.
MAX_CHECKPOINTS_SCANNED: Final = 64
MAX_CHECKPOINT_BYTES: Final = 262_144
_CHECKPOINT_NUMBER_RE: Final = re.compile(r"^checkpoint-(?:cycle-)?(\d+)\.json$")

#: Source paths that make the workspace packages importable inside the runner
#: image. The image bakes the workspace source (`COPY packages`) but `uv sync
#: --frozen` installs only the root meta-package's dependencies — and
#: `maistro-rsi` is deliberately NOT one of them (it is an optional member,
#: present in `[tool.uv.sources]` only), so without this the loop's first
#: import dies with "No module named maistro_rsi". Same fact the wrapper ships:
#: `tools/run_rsi_isolated.sh` line 57 (`PACKAGE_PATHS`) passed via
#: `-e PYTHONPATH=` on every run. Paths are relative to the image's
#: WORKDIR /workspace. Keep in step with that line.
PYTHONPATH_IN_CONTAINER = (
    "packages/maistro-core/src:packages/maistro-evolve/src:"
    "packages/maistro-rsi/src:packages/maistro-bootstrap/src"
)

#: The runner image's virtualenv interpreter. Candidate execution runs under
#: the credential-boundary base env (`candidate_env()`), whose PATH is the
#: literal ``/usr/local/bin:/usr/bin:/bin`` — so a bare ``python`` in a
#: forwarded profile resolves to the python:3.12-slim BASE interpreter, which
#: has neither pytest nor the workspace install: `Dockerfile.rsi-runner` bakes
#: both into ``/workspace/.venv`` only. Dispatch resolves the profile's
#: interpreter to the venv before forwarding, so the vector policy approved is
#: the vector that can actually run (Codex review, #509).
RUNNER_VENV_PYTHON = "/workspace/.venv/bin/python"

#: The git config file `launch()` writes into the report dir (which is mounted
#: at REPORT_MOUNT_TARGET) and advertises via GIT_CONFIG_GLOBAL. It marks the
#: read-only source mount and its gitdir as safe for the container's user —
#: see container_argv for why a config file and not the env mechanism.
GIT_CONFIG_FILENAME = "gitconfig"


class DispatchError(RuntimeError):
    """The container backend could not start or lost a run. Surfaces as `errored`."""


class ContainmentUnavailable(RuntimeError):
    """The host evidences no ADR-093 Tier 2+ boundary for an unattended run.

    This is the slice-2 reconciliation of epic #552: the dispatch used to
    launch its hardened container on whatever runtime the daemon defaults to
    (``runc`` — Tier 3), which ADR-093 itself calls "a guardrail against
    accidents and prompt-injection mistakes, not a security boundary". An
    HTTP-initiated RSI run is unattended candidate execution, so its floor is
    the autonomous one: Tier 2 (gVisor) or better, or the run refuses.
    """


@dataclass(frozen=True)
class Containment:
    """The evidenced boundary one contained run launches under.

    ``tier`` is the canonical substrate's tier literal (``maistro.sandbox``);
    ``runtime`` is the OCI runtime the daemon must be told to use — the same
    names the canonical backends launch under (``KataSandboxBackend`` runs
    ``--runtime=kata``; the gVisor ladder runs ``--runtime=runsc``).
    """

    tier: str
    runtime: str


#: Canonical isolation tier → the OCI runtime that provides it. Order matters:
#: the strongest evidenced tier wins, mirroring ADR-093 decision 5's ladder.
_TIER_RUNTIMES: Final[tuple[tuple[str, str], ...]] = (("vm", "kata"), ("gvisor", "runsc"))

#: How long one tier-evidence answer is reused. The canonical probe spawns a
#: real guest on the Kata path (seconds, not milliseconds), and it runs on
#: every attestation question — the launch gate, the status surface — so it
#: is cached briefly rather than re-answered per call. ``refresh=True``
#: forces a re-probe (used by the receipt tests and an operator who just
#: installed a runtime).
CONTAINMENT_CACHE_TTL_S: Final = 300.0

_containment_lock = threading.Lock()
_containment_cache: tuple[float, Containment | None, str] | None = None


def _tier_evidence() -> tuple[str, ...]:
    """The isolation tiers the canonical substrate evidences for this host.

    A seam, deliberately: the answer is a measurement (``maistro.sandbox.``
    ``detect_host_capabilities`` — device node, runtime binaries, functional
    probes), never a configuration value, so there is nothing for a request
    or an env var to widen. Tests inject evidence; production always runs the
    canonical probe. Deferred import: a requirements-only backend deploy that
    ships without maistro-core must read as "cannot attest", not crash the
    route.
    """
    try:
        from maistro.sandbox.detect import detect_host_capabilities
    except ImportError as exc:
        raise ContainmentUnavailable(
            f"the canonical isolation substrate is not importable in this "
            f"process ({exc.__class__.__name__}); install maistro-core"
        ) from exc
    return tuple(detect_host_capabilities().tiers)


def containment(*, refresh: bool = False) -> Containment:
    """The Tier 2+ boundary this host evidences, or `ContainmentUnavailable`.

    Consumes the canonical substrate's detection — not a Conductor-owned
    selector, which is exactly the private-authority shape the slice plan
    retires. The strongest evidenced tier wins (ADR-093 decision 5); anything
    below the autonomous floor refuses with the probe's own reasons attached,
    so the operator's next step is named rather than implied.
    """
    global _containment_cache
    now = time.monotonic()
    with _containment_lock:
        if not refresh and _containment_cache is not None and _containment_cache[0] > now:
            evidence, reason = _containment_cache[1], _containment_cache[2]
        else:
            evidence, reason = None, None
            try:
                tiers = _tier_evidence()
            except ContainmentUnavailable as exc:
                reason = str(exc)
            except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
                reason = f"the canonical isolation probe itself failed: {exc}"
            else:
                for tier, runtime in _TIER_RUNTIMES:
                    if tier in tiers:
                        evidence = Containment(tier=tier, runtime=runtime)
                        break
                else:
                    reason = (
                        "the host evidences no ADR-093 Tier 2+ isolation backend "
                        f"(strongest available: {', '.join(tiers) if tiers else 'none'}); "
                        "autonomous RSI runs refuse on a Tier 3-only host — install "
                        "gVisor (runsc) or the Kata deployment profile"
                    )
            _containment_cache = (
                now + CONTAINMENT_CACHE_TTL_S,
                evidence,
                reason or "the canonical isolation probe itself failed",
            )
        if evidence is None:
            raise ContainmentUnavailable(reason)
        return evidence


def _settings() -> Any:
    """The Conductor's settings, imported at call time.

    Deferred for the same reason ``rsi_execution_policy`` defers it: the flat
    backend layout resolves ``config`` via ``sys.path``, and a module-scope
    import would make this module unimportable from the tests of other
    packages that reach into it statically.
    """
    from config import get_settings

    return get_settings()


def _docker_env(name: str, default: str) -> str:
    raw = getattr(_settings(), name, "") or ""
    return raw.strip() or default


def runner_image() -> str:
    return _docker_env("rsi_runner_image", DEFAULT_RUNNER_IMAGE)


def gateway_url() -> str:
    return _docker_env("rsi_gateway_url", DEFAULT_GATEWAY_URL)


def work_root() -> Path:
    """Host root under which per-run report directories are derived."""
    configured = (getattr(_settings(), "rsi_work_root", "") or "").strip()
    root = Path(configured).expanduser() if configured else Path(tempfile.gettempdir())
    root.mkdir(parents=True, exist_ok=True)
    # Publish for maistro_rsi.promotion_review export containment (realpath +
    # startswith against RSI_WORK_ROOT). setdefault keeps an operator's env.
    os.environ.setdefault("RSI_WORK_ROOT", str(root.resolve()))
    return root


def _run_docker(
    args: list[str], *, timeout_s: float | None = 60
) -> subprocess.CompletedProcess[str]:
    """One docker CLI call, as an argument vector, with the caller's timeout."""
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout_s,
        check=False,
    )


def unavailability_reason() -> str | None:
    """Why the dispatch backend cannot attest, or `None` when it can.

    Three distinct failures, each named: a missing CLI, an unreachable daemon,
    and an absent image read differently to an operator — the first two mean
    "give this process Docker", the third means "build the runner image".
    Answering only "docker available: true/false" would send every one of
    those operators down the same blind alley.
    """
    if shutil.which("docker") is None:
        return "the docker CLI is not on this process's PATH"
    probe = _run_docker(["info", "--format", "ok"], timeout_s=15)
    if probe.returncode != 0:
        return "the docker daemon is not reachable from this process"
    image = _run_docker(["image", "inspect", runner_image()], timeout_s=15)
    if image.returncode != 0:
        return (
            f"runner image {runner_image()} is not present — build it with "
            f"`docker build -f Dockerfile.rsi-runner -t {runner_image()} .`"
        )
    # The ADR-093 autonomous floor (epic #552 slice 2): CLI, daemon and image
    # together still say nothing about the BOUNDARY the guest launches under.
    # A daemon whose only runtime is runc contains accidents, not adversaries.
    try:
        containment()
    except ContainmentUnavailable as refused:
        return f"the isolation floor is not met — {refused}"
    return None


def backend_available() -> bool:
    """Whether this process can launch the contained loop right now.

    The attestation ``rsi_execution_policy.require_isolation()`` rests on. It
    deliberately answers the whole question — CLI, daemon, and the image that
    actually contains the loop — because an attestation that answers a
    narrower question than the one being asked reads as containment to every
    caller.
    """
    return unavailability_reason() is None


@dataclass(frozen=True)
class DispatchSpec:
    """Everything one contained run needs, already resolved by the policy.

    Built by the service from values the route resolved at the trust boundary:
    an authorized repository, a named test profile as an argument vector, and
    output directories derived from the run id. Nothing here comes from the
    request as a path or a command.
    """

    run_id: str
    repo: Path
    test_argv: tuple[str, ...]
    cycles: int
    report_dir: Path
    agent_turns: int = 6
    model: str | None = None
    objective: str = ""
    targets: list[str] = field(default_factory=list)
    use_fitness: bool = False
    coverage_source: str = "."
    coverage_pytest_args: str = ""
    scout: bool = False
    genome_models: list[str] = field(default_factory=list)
    roster_size: int = 4
    report_every: int = 1


def build_spec(
    *,
    run_id: str,
    repo: Path,
    test_argv: tuple[str, ...],
    cycles: int,
    agent_turns: int,
    model: str | None,
    objective: str,
    targets: list[str],
    use_fitness: bool,
    coverage_source: str,
    coverage_pytest_args: str,
    scout: bool,
    genome_models: list[str],
    roster_size: int,
) -> DispatchSpec:
    """A spec whose report directory is derived from the run id (#305 carries).

    The request never names an output directory — the route refuses those —
    and the derivation lives here so the directory the Conductor polls and the
    directory the container writes are the same fact, not two spellings that
    can drift.
    """
    report_dir = work_root() / f"rsi-{run_id}" / "reports"
    return DispatchSpec(
        run_id=run_id,
        repo=repo,
        test_argv=tuple(test_argv),
        cycles=cycles,
        report_dir=report_dir,
        agent_turns=agent_turns,
        model=model,
        objective=objective,
        targets=list(targets),
        use_fitness=use_fitness,
        coverage_source=coverage_source,
        coverage_pytest_args=coverage_pytest_args,
        scout=scout,
        genome_models=list(genome_models),
        roster_size=roster_size,
    )


def _container_user() -> list[str]:
    """`--user` matching this process, so the loop can write the report mount.

    The runtime strips every capability (`--cap-drop=ALL`), and with them root
    loses CAP_DAC_OVERRIDE — a container running as root canNOT write a report
    directory owned by the host user (observed as EACCES on the loop's
    checkpoint write). Running
    the loop as THIS process's uid:gid makes the mount writable through
    ordinary permissions and keeps the loop unprivileged inside the container —
    the image-level `USER` fix the wrapper documents, applied at run time
    where the uid is actually known. POSIX only: Windows has no uid model, and
    its bind mounts do not enforce these bits.
    """
    if not hasattr(os, "getuid"):
        return []
    gid = os.getgid() if hasattr(os, "getgid") else os.getuid()
    return ["--user", f"{os.getuid()}:{gid}"]


def _resolve_runner_interpreter(test_argv: tuple[str, ...]) -> list[str]:
    """Point a bare leading interpreter token at the image's virtualenv.

    The built-in profiles (and any operator overlay) start with ``python``;
    under the base env's pinned PATH that name resolves to the base-image
    interpreter, which cannot import pytest. Only argv[0] is rewritten: it is
    the token exec actually resolves, and an argument that merely says
    ``python`` is candidate data, not an executable.
    """
    argv = list(test_argv)
    # Bare names only: an absolute interpreter path in a profile is an
    # explicit choice, not an ambiguity to second-guess.
    if argv and argv[0] in {"python", "python3"}:
        argv[0] = RUNNER_VENV_PYTHON
    return argv


def container_argv(spec: DispatchSpec) -> list[str]:
    """The full ``docker run`` argument vector for one contained run.

    Every value crosses as an argv token or an environment variable — the same
    rule ``tools/run_rsi_isolated.sh`` learned twice (#309): nothing free-text
    is ever interpolated into shell source, because there is no shell here at
    all. The container-side command is the loop's own argv (``--test-argv``
    carries the policy-resolved vector), so the only process that ever parses
    a command line is the container runtime itself.
    """
    repo_mount = f"{spec.repo.resolve()}:{REPO_MOUNT_TARGET}:ro"
    report_mount = f"{spec.report_dir}:{REPORT_MOUNT_TARGET}"
    network = (getattr(_settings(), "rsi_container_network", "") or "").strip()
    if not network:
        network = _detect_gateway_network()
    image = runner_image()
    # The boundary is the daemon's runtime, and it comes from the canonical
    # tier evidence, not from a default: on a Tier 3-only host this raises
    # (ContainmentUnavailable) and the run refuses instead of launching a
    # shared-kernel container behind the autonomous floor (ADR-093, slice 2).
    runtime = containment().runtime
    resolved_argv = _resolve_runner_interpreter(spec.test_argv)

    loop_cmd: list[str] = [
        "/workspace/.venv/bin/python",
        "-m",
        "maistro_rsi",
        "run",
        "--repo",
        REPO_MOUNT_TARGET,
        # Parsed but never executed inside the container (argparse requires
        # it): the display form of the policy-resolved vector, exactly what
        # the service used to hand LocalRsiConfig as test_command. `--test-argv`
        # below WINS in LocalRsiLoop._run_tests, and it is what runs — with no
        # shell on either side of the boundary.
        "--test-cmd",
        " ".join(resolved_argv),
        "--test-argv",
        json.dumps(resolved_argv),
        "--cycles",
        str(spec.cycles),
        "--report-every",
        str(spec.report_every),
        "--report-dir",
        REPORT_MOUNT_TARGET,
        "--export-patches",
        f"{REPORT_MOUNT_TARGET}/export",
        "--work-root",
        WORK_ROOT_IN_CONTAINER,
        "--agent-turns",
        str(spec.agent_turns),
    ]
    if spec.use_fitness:
        loop_cmd += ["--fitness"]
    if spec.model:
        loop_cmd += ["--model", spec.model]
    if spec.objective:
        loop_cmd += ["--objective", spec.objective]
    if spec.targets:
        loop_cmd += ["--targets", ",".join(spec.targets)]
    if spec.coverage_pytest_args:
        loop_cmd += [
            "--coverage-source",
            spec.coverage_source,
            "--coverage-pytest-args",
            spec.coverage_pytest_args,
        ]
    if spec.scout:
        loop_cmd += ["--scout"]
    if spec.genome_models:
        loop_cmd += [
            "--genome-db",
            f"{REPORT_MOUNT_TARGET}/population.db",
            "--genome-models",
            ",".join(spec.genome_models),
            "--roster-size",
            str(spec.roster_size),
        ]

    argv: list[str] = [
        "run",
        "--detach",
        "--rm",
        "--name",
        f"rsi-run-{spec.run_id}",
        "--label",
        f"{RUN_ID_LABEL}={spec.run_id}",
        "--network",
        network,
        # The evidenced Tier 2+ boundary: the daemon boots the guest under the
        # runtime the canonical substrate evidenced (kata = hardware VM,
        # runsc = gVisor user-space kernel). Never a bare `runc` default.
        "--runtime",
        runtime,
        # The gateway is published to host-loopback only; this is the fallback
        # route to it when the container is NOT on the gateway's compose
        # network.
        "--add-host=host.docker.internal:host-gateway",
        "--memory",
        _docker_env("rsi_container_memory", DEFAULT_MEMORY),
        "--cpus",
        _docker_env("rsi_container_cpus", DEFAULT_CPUS),
        "--pids-limit",
        _docker_env("rsi_container_pids", DEFAULT_PIDS),
        "--security-opt=no-new-privileges",
        "--cap-drop=ALL",
        *_container_user(),
        "-v",
        repo_mount,
        "-v",
        report_mount,
        "-e",
        f"LITELLM_URL={gateway_url()}",
        "-e",
        f"LITELLM_BASE_URL={gateway_url()}",
        "-e",
        f"LITELLM_PROXY_URL={gateway_url()}",
        "-e",
        f"LITELLM_API_BASE={gateway_url()}/v1",
    ]
    for key in _gateway_credentials():
        argv += ["-e", key]
    argv += ["-e", f"PYTHONPATH={PYTHONPATH_IN_CONTAINER}"]
    # The mounted authorized checkout is owned by the HOST user; the container
    # runs as the image's own user, so git's dubious-ownership guard would
    # refuse the one repo this container exists to read (git ≥2.35.2). The
    # allowance reaches git as a global config file `launch()` writes into the
    # report dir before starting the container (GIT_CONFIG_GLOBAL), because the
    # clone-time ownership check ignores command-line-scoped config — env
    # GIT_CONFIG_* entries pass `git log` yet are ignored by `git clone`.
    # Entries name exactly the mount target and its gitdir, never a wildcard:
    # this container exists to read one path, and no other.
    argv += ["-e", f"GIT_CONFIG_GLOBAL={REPORT_MOUNT_TARGET}/{GIT_CONFIG_FILENAME}"]
    argv += [image, *loop_cmd]
    return argv


def _detect_gateway_network() -> str:
    """The compose network the gateway container is actually on.

    Compose names the default network ``<project>_default``, which varies by
    layout, so hardcoding one breaks the other — the same detection the
    wrapper does, keyed on the fixed ``maistro-litellm`` container name.
    """
    probe = _run_docker(
        [
            "inspect",
            "maistro-litellm",
            "--format",
            '{{range $k,$_ := .NetworkSettings.Networks}}{{$k}}{{"\\n"}}{{end}}',
        ],
        timeout_s=15,
    )
    for line in (probe.stdout or "").splitlines():
        candidate = line.strip()
        if candidate:
            return candidate
    return "bridge"


def _gateway_credentials() -> list[str]:
    """`-e KEY=VALUE` entries for the gateway key, taken from this process.

    The container needs the key to reach the gateway; keeping the key out of
    the *agent's* subprocesses is the loop's own job (its ``_SAFE_ENV``
    curation), just as it is under the wrapper's mounted ``.env``. Only the
    credential variables cross — the rest of this process's environment stays
    on this side of the boundary.
    """
    entries: list[str] = []
    seen: set[str] = set()
    for name in ("LITELLM_MASTER_KEY", "LITELLM_PROXY_KEY", "LITELLM_API_KEY"):
        value = os.environ.get(name)
        if value and name not in seen:
            seen.add(name)
            entries.append(f"{name}={value}")
    return entries


def launch(spec: DispatchSpec) -> str:
    """Start the contained run; return the container id.

    Raises ``DispatchError`` with the CLI's own stderr on failure — the run
    record shows an operator-facing summary, so the raw docker error stays
    here, in the server log, one frame away from the argv that caused it.
    """
    spec.report_dir.mkdir(parents=True, exist_ok=True)
    _write_gitconfig(spec.report_dir)
    argv = container_argv(spec)
    try:
        probe = _run_docker(argv, timeout_s=120)
    except subprocess.TimeoutExpired as exc:
        raise DispatchError("docker did not answer the run request in time") from exc
    if probe.returncode != 0:
        raise DispatchError(
            f"docker refused the run request (exit {probe.returncode}): "
            f"{(probe.stderr or probe.stdout or '').strip()[:400]}"
        )
    container_id = (probe.stdout or "").strip().splitlines()[-1] if probe.stdout else ""
    if not container_id:
        raise DispatchError("docker started no container and reported no id")
    return container_id


def _write_gitconfig(report_dir: Path) -> None:
    """The global git config the container reads (GIT_CONFIG_GLOBAL).

    Written host-side into the server-derived report dir before the container
    starts. Static content — the two safe paths and nothing else — so an
    attacker who could influence this file could only widen the ownership
    guard for paths the container can already read read-only.
    """
    (report_dir / GIT_CONFIG_FILENAME).write_text(
        f"[safe]\n\tdirectory = {REPO_MOUNT_TARGET}\n\tdirectory = {REPO_MOUNT_TARGET}/.git\n",
        encoding="utf-8",
    )


def stop_container(container_id: str) -> bool:
    """Stop a dispatched container. Bounded, idempotent, best-effort.

    A stop that times out does not raise: the container is wedged, not
    unkillable, and ``wait()`` still reaps its exit code when it eventually
    dies. Returning ``False`` means "it was already gone", which for
    cancellation is success by another name.
    """
    try:
        probe = _run_docker(
            ["stop", "--time", str(STOP_TIMEOUT_S), container_id], timeout_s=STOP_TIMEOUT_S + 30
        )
    except subprocess.TimeoutExpired:
        return True
    return probe.returncode == 0


def wait(container_id: str) -> int:
    """Block until the container exits; return its exit code.

    The one blocking call the service drives from a thread. If docker itself
    goes away mid-run (daemon restart without live-restore), the wait fails —
    and a run the backend can no longer observe must be reported errored, not
    left ``running`` forever against a container that no longer exists.
    """
    try:
        # No timeout: an RSI run is long by design, and `docker wait` returns
        # the moment the container exits however long that takes.
        probe = _run_docker(["wait", container_id], timeout_s=None)
    except subprocess.TimeoutExpired as exc:  # pragma: no cover — unreachable with no timeout
        raise DispatchError("docker stopped answering while waiting on the run") from exc
    if probe.returncode == 0 and (probe.stdout or "").strip().isdigit():
        return int(probe.stdout.strip())
    state = _inspect_exit_code(container_id)
    if state is not None:
        return state
    raise DispatchError(
        f"lost contact with the runner container ({(probe.stderr or '').strip()[:200]})"
    )


def _inspect_exit_code(container_id: str) -> int | None:
    probe = _run_docker(["inspect", "--format", "{{.State.ExitCode}}", container_id], timeout_s=15)
    out = (probe.stdout or "").strip()
    if probe.returncode == 0 and out.isdigit():
        return int(out)
    return None


def _checkpoint_sort_key(path: Path) -> tuple[int, int, str]:
    """Order checkpoints by cycle recency instead of filename order.

    The loop writes unpadded names (``checkpoint-cycle-100.json``) plus a
    terminal ``checkpoint-final.json``. Lexicographic sorting places
    ``cycle-100`` before ``cycle-99`` and drops it once the directory exceeds
    ``MAX_CHECKPOINTS_SCANNED``; ranking ``final`` above numeric cycle indices
    above arbitrary names retains the newest progress under the same bound.
    """
    name = path.name
    if name == "checkpoint-final.json":
        return (2, 0, name)
    match = _CHECKPOINT_NUMBER_RE.match(name)
    if match is not None:
        return (1, int(match.group(1)), name)
    return (0, 0, name)


def poll_reports(report_dir: Path) -> dict[str, int]:
    """Cycle/promotion counts from the newest checkpoint the container wrote.

    The container writes ``checkpoint-*.json`` into the mounted report dir —
    the only channel through which run progress crosses back to the host.
    That channel is ALSO the one place a contained-but-curious candidate can
    write data this process will parse, so the poll is bounded and skeptical:
    only the newest checkpoints are read, oversized files are skipped unread,
    and a missing or half-written checkpoint is not an error — the poller
    reads again on its next tick, and an unreadable *newest* checkpoint falls
    back to the newest readable one rather than reporting zeros the UI would
    read as "no progress".
    """
    if not report_dir.is_dir():
        return {}
    best: dict[str, int] = {}
    best_cycles = -1
    # Bounded: a report dir flooded with checkpoints (or one giant file) is
    # untrusted output, and parsing it without a ceiling would turn the
    # container's filesystem into this process's memory budget.
    checkpoints = sorted(report_dir.glob("checkpoint-*.json"), key=_checkpoint_sort_key)[
        -MAX_CHECKPOINTS_SCANNED:
    ]
    for path in checkpoints:
        try:
            if path.stat().st_size > MAX_CHECKPOINT_BYTES:
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        cycles = data.get("cycles_run")
        if not isinstance(cycles, int) or cycles < 0 or cycles < best_cycles:
            continue
        best_cycles = cycles
        promotions = data.get("promotions")
        best = {
            "cycles_run": cycles,
            "promotions": promotions if isinstance(promotions, int) and promotions >= 0 else 0,
        }
    return best


def final_summary(report_dir: Path) -> str | None:
    """The operator-facing one-liner from the run's last checkpoint."""
    counts = poll_reports(report_dir)
    if not counts:
        return None
    return (
        f"{counts.get('promotions', 0)} promotion(s) across {counts.get('cycles_run', 0)} cycle(s)"
    )


def describe(spec: DispatchSpec) -> str:
    """Human-readable echo of what would run, for logs — never a command line."""
    try:
        runtime = containment().runtime
    except ContainmentUnavailable:
        runtime = "?"
    return (
        f"run={spec.run_id} image={runner_image()} runtime={runtime} repo={spec.repo} "
        f"test_argv={shlex.join(_resolve_runner_interpreter(spec.test_argv))} "
        f"cycles={spec.cycles} report_dir={spec.report_dir}"
    )
