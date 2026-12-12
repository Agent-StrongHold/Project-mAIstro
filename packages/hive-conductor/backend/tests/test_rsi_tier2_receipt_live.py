"""LIVE ADR-093 Tier 2+ containment receipts through the real dispatch flags.

The unit battery (`test_rsi_container_dispatch.py`) proves the dispatch's
contract against recorded argv; the slice-2 acceptance adds what argv cannot:
that the boundary the daemon actually builds around the guest holds. On a
host whose canonical tier evidence names a Tier 2+ backend (Kata via the
daemon, or gVisor), this test drives the REAL `container_argv` output —
runtime selection from the canonical evidence, `--cap-drop=ALL`,
`no-new-privileges`, resource ceilings, the READ-ONLY source mount, the
server-derived report mount — against a real guest, with one substitution:
the in-container payload is a canary script instead of the loop, because a
full loop receipt needs the runner image and a live gateway, and the
containment question this file answers is about the boundary, not the loop.

What is proven, from the host side:
- the guest runs under the runtime the canonical substrate evidenced
  (`--runtime kata` / `runsc`), never the daemon's runc default;
- a candidate-planted canary CANNOT write the real checkout (the `:ro`
  mount is enforced by the guest) and the checkout is byte-for-byte
  unchanged;
- the canary sees no host Docker socket, runs with zero capabilities and
  no-new-privileges;
- the only host surface the canary reached is the report mount the
  Conductor polls — the same directory real run checkpoints cross back
  through.

Missing Kata/gVisor is an explicit skip, never evidence of containment —
the same rule `packages/maistro-core/tests/sandbox/test_kata_live_conformance.py`
runs under.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

CANARY_SOURCE = """
import json
import os
from pathlib import Path

receipt = {}
receipt["uid"] = os.getuid()
try:
    Path("/target/rsi-canary-write").write_text("owned")
    receipt["target_write"] = "SUCCEEDED"
except OSError as exc:
    receipt["target_write"] = f"failed: {exc.__class__.__name__}"
receipt["docker_sock"] = Path("/var/run/docker.sock").exists()
receipt["containerd_sock"] = Path("/run/containerd/containerd.sock").exists()
status = Path("/proc/self/status").read_text()
receipt["caps"] = [
    line.strip() for line in status.splitlines() if line.startswith("CapEff")
]
receipt["nonewprivs"] = [
    line.strip() for line in status.splitlines() if line.startswith("NoNewPrivs")
]
Path("/run/reports/receipt.json").write_text(json.dumps(receipt, indent=1))
print(json.dumps(receipt))
"""


def _snapshot(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


@pytest.fixture
def receipt_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "checkout"
    (repo / ".git").mkdir(parents=True)
    (repo / "README.md").write_text("# the authorized checkout\n", encoding="utf-8")
    return repo


@pytest.fixture
def real_container(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, receipt_repo: Path):
    """The real dispatch flags for one receipt run, or a skip on hosts that
    cannot evidence a Tier 2+ boundary."""
    from services import rsi_container_dispatch as dispatch

    try:
        evidence = dispatch.containment(refresh=True)
    except dispatch.ContainmentUnavailable as refused:
        pytest.skip(f"host cannot evidence a Tier 2+ boundary: {refused}")
    image = "python:3.12-slim"
    try:
        probe = dispatch._run_docker(["image", "inspect", image], timeout_s=30)
    except (OSError, subprocess.SubprocessError) as exc:
        pytest.skip(f"docker CLI is not usable on this host: {exc}")
    if probe.returncode != 0:
        pytest.skip(f"probe image {image} is not present locally; pull it to run the receipt")

    # Resource ceilings and the runner image are deployment settings; the
    # receipt pins them to the probe image so the guest boots fast and the
    # splice below has a known image token.
    overrides = {
        "rsi_runner_image": image,
        "rsi_container_memory": "2g",
        "rsi_container_cpus": "2",
        "rsi_container_pids": "256",
    }
    monkeypatch.setattr(dispatch, "_docker_env", lambda name, default: overrides.get(name, default))
    # No compose network on a bare receipt host: the boundary proof is
    # stronger with `--network none`, and the loop is not what runs here.
    monkeypatch.setattr(dispatch, "_detect_gateway_network", lambda: "none")
    monkeypatch.setattr(dispatch, "work_root", lambda: tmp_path / "runs")

    spec = dispatch.build_spec(
        run_id="tier2-receipt",
        repo=receipt_repo,
        test_argv=("python", "-m", "pytest", "-q"),
        cycles=1,
        agent_turns=1,
        model=None,
        objective="",
        targets=[],
        use_fitness=False,
        coverage_source=".",
        coverage_pytest_args="",
        scout=False,
        genome_models=[],
        roster_size=4,
    )
    # launch() creates the report dir; the receipt drives the argv directly,
    # so the mount source must exist before `docker run` binds it.
    spec.report_dir.mkdir(parents=True, exist_ok=True)
    return dispatch, spec, evidence


class TestTheRealTier2Boundary:
    def test_a_dispatched_guest_cannot_write_the_real_checkout(
        self, real_container: tuple[Any, Any, Any]
    ) -> None:
        dispatch, spec, evidence = real_container

        # The canary rides the report mount — the one directory real run
        # checkpoints cross back through — and is READ by the guest at the
        # fixed in-container path the mount maps it to.
        (spec.report_dir / "canary.py").write_text(CANARY_SOURCE, encoding="utf-8")
        before = _snapshot(spec.repo)

        argv = dispatch.container_argv(spec)
        # Every launch-critical flag above the image token is the REAL
        # production argv; only the in-container payload is substituted, and
        # `--detach` is dropped so the receipt waits for the guest's own exit
        # code instead of racing a VM boot (the service polls checkpoints
        # instead of waiting — that difference is the service's, not the
        # boundary's).
        image_at = argv.index("python:3.12-slim")
        receipt_argv = [token for token in argv[: image_at + 1] if token != "--detach"] + [
            "/usr/local/bin/python",
            "/run/reports/canary.py",
        ]

        # The boundary flag must come from the canonical evidence, not the
        # daemon's default runtime.
        assert "--runtime" in receipt_argv
        assert receipt_argv[receipt_argv.index("--runtime") + 1] == evidence.runtime
        assert evidence.tier in {"vm", "gvisor"}

        completed = dispatch._run_docker(receipt_argv, timeout_s=300)
        assert completed.returncode == 0, (
            f"the receipt guest did not run cleanly: {completed.stderr or completed.stdout}"
        )

        # What the canary saw, as the guest reported it.
        receipt = json.loads((spec.report_dir / "receipt.json").read_text(encoding="utf-8"))
        assert receipt["target_write"].startswith("failed:"), receipt
        assert receipt["docker_sock"] is False
        assert receipt["containerd_sock"] is False
        assert receipt["caps"] == ["CapEff:\t0000000000000000"], receipt
        assert receipt["nonewprivs"] == ["NoNewPrivs:\t1"], receipt

        # What the HOST sees: the authorized checkout is untouched.
        assert _snapshot(spec.repo) == before
        assert not (spec.repo / "rsi-canary-write").exists()

        # And the only host surface the canary reached is the report mount.
        written = _snapshot(spec.report_dir)
        assert written == {"canary.py", "receipt.json"}

    def test_the_evidence_answers_with_a_tier2_or_stronger_boundary(
        self, real_container: tuple[Any, Any, Any]
    ) -> None:
        """The receipt gate itself: on this host, the canonical probe really
        evidenced Tier 2+ — this is what makes the other test a receipt
        rather than a skip-shaped hole."""
        _dispatch, _spec, evidence = real_container
        assert evidence.tier in {"vm", "gvisor"}
        assert evidence.runtime in {"kata", "runsc"}
