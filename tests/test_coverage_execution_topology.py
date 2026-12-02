"""The coverage execution topology preserves every evidence obligation (#1605).

Issue #1605 moves the nine non-publish suite invocations out of
`quality.yml`'s `coverage-gate` — which used to execute them serially, after
the publish-set floor, inside the required check — and into four parallel
producer jobs. The collector then validates evidence and computes
thresholds instead of re-executing the obligation it judges.

These tests pin the boundary so it cannot quietly regress in either
direction:

- every suite invocation the serial tail executed still executes somewhere,
  with the same pytest selection, the same measured roots, the same
  environment and the same per-leg process boundary (one `coverage run`
  invocation per suite, never one shared pytest process);
- the collector runs no suite: a gate that re-runs what its producers
  measured is the duplication #1605 exists to remove;
- the 87% publish-set floor is evaluated before any non-publish data joins
  the database, over exactly the publish-set producers;
- a failed, cancelled or skipped producer turns into a red gate, not into a
  missing check or a silently smaller combine;
- no artifact is combined unless its evidence manifest binds it to the exact
  candidate, run and attempt being judged.

The obligation table below is the reviewed inventory of what the serial tail
ran at head 4f2ea7c4 (verified against the #1605 baseline and the #974/#949
additions). Changing a pytest selection here is changing what the gate can
see; it fails these tests so the change has to be read, not absorbed.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / ".github" / "workflows" / "quality.yml"
STAMP_ACTION = ROOT / ".github" / "actions" / "stamp-coverage" / "action.yml"

#: producer id -> (measured roots, pytest selections). Exactly the invocations
#: the pre-#1605 serial tail executed, verbatim, in tail order within each
#: group. `coverage-services` + `coverage-registry-ext` + `coverage-hive` +
#: `coverage-scripts` are the tail's nine `coverage run` legs regrouped; the
#: three pre-existing producers (coverage-unit, coverage-archive,
#: coverage-postgres) keep their own pinned digests in
#: tests/fixtures/ci_quality_obligations.json.
PRODUCER_OBLIGATIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "coverage-services": (
        (
            "packages/maistro-server/src/maistro_server",
            "packages/maistro-turing/src/maistro_turing",
            "packages/maistro-turing/backend",
            "packages/maistro-design/src/maistro_design",
        ),
        (
            "packages/maistro-server/tests --timeout=30 -q",
            "packages/maistro-turing/tests --timeout=30 -q",
            "packages/maistro-turing/backend/tests --timeout=30 -q",
            "packages/maistro-design/tests --timeout=30 -q",
        ),
    ),
    "coverage-registry-ext": (
        (
            "packages/maistro-registry/src/maistro_registry",
            "packages/maistro-ext-harness/src/maistro_ext_harness",
            "packages/maistro-ext-sdk/src/maistro_ext_sdk",
        ),
        (
            "packages/maistro-registry/tests tests/test_check_citation_status.py"
            " tests/tools/registry/test_cli.py tests/tools/registry/test_validator.py"
            " --timeout=30 -q",
            "packages/maistro-ext-harness/tests --timeout=30 -q",
            "packages/maistro-ext-sdk/tests --timeout=30 -q",
        ),
    ),
    "coverage-hive": (
        ("packages/hive-conductor/backend",),
        ("packages/hive-conductor/backend/tests --timeout=30 -q",),
    ),
    "coverage-scripts": (
        ("scripts",),
        (
            "tests/ tests/test_model_check_consumer_claim.py"
            " packages/maistro-core/tests/extensions/test_lifecycle_proof.py"
            " --timeout=30 -q",
        ),
    ),
}
NEW_PRODUCERS = tuple(PRODUCER_OBLIGATIONS)
PUBLISH_PRODUCERS = ("coverage-unit", "coverage-archive")
SERVICE_PRODUCERS = ("coverage-postgres",)
ALL_PRODUCERS = (*PUBLISH_PRODUCERS, *SERVICE_PRODUCERS, *NEW_PRODUCERS)

PUBLISH_SET_SUITES = (
    "packages/maistro-core/tests",
    "packages/maistro-canvas/tests",
    "packages/maistro-evolve/tests",
    "packages/maistro-rsi/tests",
    "packages/maistro-bootstrap/tests",
)


@pytest.fixture(scope="module")
def workflow():
    return yaml.safe_load(QUALITY.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def gate(workflow):
    return workflow["jobs"]["coverage-gate"]


def _steps(job):
    return job.get("steps") or []


def _run_texts(job):
    return [step["run"] for step in _steps(job) if isinstance(step.get("run"), str)]


def _step(job, name):
    for step in _steps(job):
        if step.get("name") == name:
            return step
    raise AssertionError(f"step {name!r} missing from job")


def _with_inputs(step):
    return step.get("with") or {}


# ----- the producer side: every obligation still executes, identically -----


@pytest.mark.parametrize("producer", NEW_PRODUCERS)
def test_every_moved_obligation_executes_verbatim_in_its_producer(workflow, producer):
    sources, suites = PRODUCER_OBLIGATIONS[producer]
    job = workflow["jobs"][producer]

    run_text = "\n".join(_run_texts(job))
    # Comment lines inside a `run:` block explain the legs and quote other
    # producers' sources (`--source=scripts`); they are documentation, not
    # executions, and are excluded from both scans.
    executed = "\n".join(
        line for line in run_text.splitlines() if not line.lstrip().startswith("#")
    )
    measured = re.findall(r"--source=(\S+)", executed)
    assert measured == list(sources), f"{producer}'s measured roots drifted"

    # Line continuations may wrap a selection; the suite identity is the
    # whitespace-normalized command bash actually runs.
    flat = re.sub(r"\s+", " ", executed.replace("\\\n", " "))
    for suite in suites:
        assert suite in flat, f"{producer} no longer executes {suite!r} verbatim"

    # One `coverage run` invocation per suite: the serial tail ran each suite
    # in its own process (cross-suite state pollution is why — see the
    # structlog/`sys.modules` incidents the split producers cite). A merged
    # pytest process would change the semantics, not just the topology.
    assert executed.count("coverage run") == len(suites), (
        f"{producer} must run exactly one coverage invocation per suite "
        "(the tail's process boundary is part of the obligation)"
    )


def test_every_moved_obligation_is_in_the_table(workflow):
    """No coverage producer exists that these tests do not pin."""
    coverage_jobs = {name for name in workflow["jobs"] if name.startswith("coverage")}
    assert coverage_jobs == set(ALL_PRODUCERS) | {"coverage-gate"}


def test_moved_producers_keep_the_locked_dependency_profile(workflow):
    """The tail ran under `uv sync --locked --all-extras`; substituting a
    smaller profile would silently change what the suites can import (#1605:
    do not substitute an all-extras profile — or anything else — for a
    different supported one)."""
    for producer in NEW_PRODUCERS:
        run_text = "\n".join(_run_texts(workflow["jobs"][producer]))
        assert "uv sync --locked --all-extras" in run_text, producer


def test_hive_requirements_install_stays_quarantined_in_hive(workflow):
    """hive-conductor's requirements.txt resolves outside the lock. The tail
    installed it last so it could not perturb the pure-extras legs; separate
    jobs make that isolation structural."""
    for producer in NEW_PRODUCERS:
        run_text = "\n".join(_run_texts(workflow["jobs"][producer]))
        installed_here = "requirements.txt" in run_text
        assert installed_here == (producer == "coverage-hive"), producer


def test_root_producer_keeps_its_environment_identities(workflow):
    """The scripts producer needs MAISTRO_PROD_PROBE_DOCKER (its live-Docker
    probe opt-out under the 30s cap) and RATCHET_BASE_REV (the #534
    self-reference refusal in the shipped-state self-checks); no other moved
    producer needs either."""
    scripts_env = (
        _step(workflow["jobs"]["coverage-scripts"], "pytest with coverage (root gates tree)").get(
            "env"
        )
        or {}
    )
    assert scripts_env.get("MAISTRO_PROD_PROBE_DOCKER") == "0"
    assert workflow["jobs"]["coverage-scripts"]["env"]["RATCHET_BASE_REV"].strip()
    for producer in ("coverage-services", "coverage-registry-ext", "coverage-hive"):
        step_envs = [
            (step.get("name"), step.get("env") or {}) for step in _steps(workflow["jobs"][producer])
        ]
        assert not any("MAISTRO_PROD_PROBE_DOCKER" in env for _, env in step_envs), producer
        assert not any("RATCHET_BASE_REV" in env for _, env in step_envs), producer


def test_root_producer_checks_out_full_history(workflow):
    """The root suite's ratchet self-checks resolve their trusted base from
    history; a shallow checkout is a documented non-passing state."""
    checkout = _steps(workflow["jobs"]["coverage-scripts"])[0]
    assert checkout["with"]["fetch-depth"] == 0


def test_no_moved_producer_executes_a_publish_set_suite(workflow):
    """The publish-set partition (#654) is unaffected by the #1605 split: the
    five unit suites execute exactly once, in coverage-unit, in every
    no-services environment."""
    for producer in NEW_PRODUCERS:
        executed = "\n".join(
            line
            for line in _run_texts(workflow["jobs"][producer])
            if not line.lstrip().startswith("#")
        )
        for suite in PUBLISH_SET_SUITES:
            assert suite not in executed, (
                f"{producer} would execute publish-set suite {suite} — "
                "a whole-suite duplicate of coverage-unit"
            )


@pytest.mark.parametrize("producer", ALL_PRODUCERS)
def test_every_producer_stamps_and_uploads_bound_evidence(workflow, producer):
    """An upload without a stamp is exactly the unprovenance'd artifact AC-4
    refuses; an upload without both files would strand one half."""
    job = workflow["jobs"][producer]
    stamp = _with_inputs(_step(job, "stamp evidence manifest"))
    assert stamp["producer"] == producer
    upload = _step(job, "upload coverage data")
    assert upload["with"]["name"] == producer
    assert upload["with"]["include-hidden-files"] is True
    assert set(upload["with"]["path"].split()) == {".coverage", "evidence.json"}
    sources = [line for line in stamp["sources"].splitlines() if line]
    suites = [line for line in stamp["suites"].splitlines() if line]
    expected_sources, expected_suites = PRODUCER_OBLIGATIONS.get(producer, (None, None))
    if expected_sources is not None:
        assert sources == list(expected_sources)
        assert suites == list(expected_suites)
    else:
        assert sources and suites, f"{producer} stamps no obligation identity"


def test_stamp_action_binds_the_base_identity_once(workflow):
    """Every producer stamps the same definition of 'the base this candidate
    was measured against' — the expression lives in the composite action, so
    twelve drifted copies cannot disagree."""
    text = STAMP_ACTION.read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    env = doc["runs"]["steps"][0]["env"]["COVERAGE_EVIDENCE_BASE"].strip()
    assert "github.event.pull_request.base.sha" in env
    assert "github.event.merge_group.base_sha" in env
    # The action drives the same fail-closed script the collector verifies with.
    assert "scripts/coverage-evidence.py stamp" in doc["runs"]["steps"][0]["run"]


# ----- the collector side: computes, never executes -----


def test_collector_executes_no_suite(gate):
    run_text = "\n".join(_run_texts(gate))
    assert "pytest" not in run_text, "the collector must not execute a suite (#1605 AC-2)"
    assert "coverage run" not in run_text, "the collector must not measure anything itself"
    for required in ("coverage combine", "coverage report", "coverage xml"):
        assert required in run_text


def test_collector_needs_are_exactly_the_producer_set(gate):
    assert gate["needs"] == list(ALL_PRODUCERS)


def test_collector_refuses_any_producer_that_did_not_succeed(gate):
    """AC-5: the gate runs `always()` and its first step evaluates the whole
    dependency set, so a failed, cancelled or skipped producer is a red gate
    — never a missing check and never a partially-combined verdict."""
    assert gate["if"] == "${{ always() }}"
    refusal = _step(gate, "Refuse failed, cancelled or skipped producers")
    assert refusal["env"]["CHECK_RESULTS"] == "${{ toJSON(needs) }}"
    invoked = refusal["run"].split()
    assert "scripts/check_ci_job_results.py" in invoked
    assert [token for token in invoked if token.startswith("coverage")] == list(ALL_PRODUCERS)


def test_collector_verifies_evidence_before_combining(gate):
    """AC-4: the verify step names every producer and precedes the combine."""
    verify = _step(gate, "Verify producer evidence against this candidate")
    run_text = verify["run"]
    for producer in ALL_PRODUCERS:
        assert f"--producer {producer}" in run_text
    step_names = [step.get("name") for step in gate["steps"]]
    assert step_names.index("Verify producer evidence against this candidate") < step_names.index(
        "combine"
    )
    # Candidate-bound: identity comes from the event, not from a constant.
    for binding in ("${{ github.sha }}", "${{ github.run_id }}", "${{ github.run_attempt }}"):
        assert binding in run_text


def test_collectors_evidence_run_does_not_precede_the_refusal(gate):
    """Order is load-bearing: refuse dead producers first, then verify
    evidence, then combine. A combine that runs while a producer is dead
    measures less than it claims."""
    names = [step.get("name") for step in gate["steps"]]
    assert (
        names.index("Refuse failed, cancelled or skipped producers")
        < names.index("Verify producer evidence against this candidate")
        < names.index("combine")
    )


def test_publish_set_floor_is_evaluated_before_nonpublish_data_joins(gate):
    """AC-3: the floor's population is exactly the publish-set producers;
    non-publish data is appended only after `--fail-under=87` has run."""
    combine = _step(gate, "combine")["run"]
    floor = combine.index("--fail-under=87")
    append = combine.index("coverage combine --append")
    assert floor < append
    declared = re.search(r"PUBLISH_PRODUCERS=\(([^)]*)\)", combine).group(1).split()
    assert declared == list(PUBLISH_PRODUCERS)
    nonpublish = re.search(r"NONPUBLISH_PRODUCERS=\(([^)]*)\)", combine).group(1).split()
    assert sorted(nonpublish) == sorted(SERVICE_PRODUCERS + NEW_PRODUCERS)
    assert combine.count("--fail-under=87") == 1, "the publish-set floor is one floor"


def test_diff_gate_thresholds_and_base_survive_the_topology_change(gate):
    """Per-file 90% line / 80% branch floors are the script's defaults, and
    the workflow must not have grown an override; the diff base stays the
    event's merge base, so a push (no candidate diff) is governed by the
    aggregate floor alone."""
    diff = _step(gate, "Diff coverage gate (per file, lines 90% / branches 80%)")
    assert diff["if"] == "github.event_name == 'pull_request' || github.event_name == 'merge_group'"
    assert diff["env"]["DIFF_BASE_SHA"] == (
        "${{ github.event.pull_request.base.sha || github.event.merge_group.base_sha }}"
    )
    run_text = re.sub(r"\s+", " ", diff["run"]).strip()
    assert run_text == (
        'uv run python scripts/check-diff-coverage.py coverage.xml \\ --base "$DIFF_BASE_SHA"'
    )


# ----- the evidence gate script itself (AC-4 fail-closed matrix) -----


@pytest.fixture(scope="module")
def evidence():
    spec = importlib.util.spec_from_file_location(
        "coverage_evidence", ROOT / "scripts" / "coverage-evidence.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


IDENTITY = {
    "candidate": "a" * 40,
    "run-id": "1234",
    "run-attempt": "2",
    "workflow": "quality",
    "event": "pull_request",
    "ref": "refs/pull/1605/merge",
    "base": "b" * 40,
}


def _produce_datafile(tmp_path: Path, tag: str = "x") -> Path:
    """A real .coverage: `verify` must accept only data coverage itself can
    read, so the tests exercise it with a genuine one, not a copy."""
    module = tmp_path / f"mod_{tag}.py"
    module.write_text("value = 1\n")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "run",
            "--branch",
            "--source",
            "scripts",
            str(module),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        env={**os.environ, "COVERAGE_FILE": str(tmp_path / ".coverage")},
        check=False,
    )
    assert (tmp_path / ".coverage").exists(), result.stderr
    return tmp_path / ".coverage"


def _capture(module, func, **kwargs) -> tuple[int, str]:
    """Run one of the module's commands in-process, capturing its verdict.

    In-process driving is deliberate and load-bearing: the #1605 diff-coverage
    gate measures every changed file under `scripts/`, so the fail-closed
    matrix has to execute the module inside the measured process — a
    subprocess re-launch cannot leave lines in that process's data file. The
    CLI-shaped behaviour under test lives in the module commands themselves.
    """
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        rc = func(**kwargs)
    return rc, buffer.getvalue()


def _verify_inprocess(
    module, tmp_path: Path, producers: tuple[str, ...] = ("coverage-x",), **identity_overrides
) -> tuple[int, str]:
    identity = {**IDENTITY, **identity_overrides}
    args = argparse.Namespace(
        dir=str(tmp_path),
        producer=list(producers),
        candidate=identity["candidate"],
        run_id=identity["run-id"],
        run_attempt=identity["run-attempt"],
        workflow=identity["workflow"],
        event=identity["event"],
        ref=identity["ref"],
        base=identity["base"],
    )
    return _capture(module, module.command_verify, args=args)


def _stamp_inprocess(
    module,
    artifact: Path,
    producer: str = "coverage-x",
    source: tuple[str, ...] = ("scripts",),
    suite: tuple[str, ...] = ("tests/ --timeout=30 -q",),
) -> tuple[int, str]:
    args = argparse.Namespace(
        producer=producer,
        source=list(source),
        suite=list(suite),
        out=str(artifact / "evidence.json"),
    )
    return _capture(module, module.command_stamp, args=args)


def _stamp_artifact(
    tmp_path: Path,
    module,
    producer: str = "coverage-x",
    source: tuple[str, ...] = ("scripts",),
    suite: tuple[str, ...] = ("tests/ --timeout=30 -q",),
    **stamp_overrides,
) -> Path:
    """Stamp a producer artifact in-process and return its directory."""
    artifact = tmp_path / producer
    artifact.mkdir(parents=True, exist_ok=True)
    rc, out = _stamp_inprocess(module, artifact, producer=producer, source=source, suite=suite)
    assert rc == 0, out
    return artifact


def test_verify_accepts_complete_bound_evidence(tmp_path, evidence, monkeypatch):
    for flag, value in {
        "GITHUB_SHA": IDENTITY["candidate"],
        "GITHUB_RUN_ID": IDENTITY["run-id"],
        "GITHUB_RUN_ATTEMPT": IDENTITY["run-attempt"],
        "GITHUB_WORKFLOW": IDENTITY["workflow"],
        "GITHUB_EVENT_NAME": IDENTITY["event"],
        "GITHUB_REF": IDENTITY["ref"],
        "COVERAGE_EVIDENCE_BASE": IDENTITY["base"],
    }.items():
        monkeypatch.setenv(flag, value)
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 0, out
    assert "verified" in out


def test_verify_refuses_a_missing_producer_artifact(tmp_path, evidence):
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "artifact is missing" in out


def test_verify_refuses_empty_coverage_data(tmp_path, evidence, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(b"")
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert ".coverage is missing or empty" in out


def test_verify_refuses_corrupted_coverage_data(tmp_path, evidence, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(b"SQLite format 3\x00 truncated nonsense")
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "not readable by coverage" in out


def test_verify_refuses_a_missing_stamp(tmp_path, evidence, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    (artifact / "evidence.json").unlink()
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "evidence.json is missing" in out


def test_verify_refuses_tampered_or_foreign_stamp(tmp_path, evidence, monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    (artifact / "evidence.json").write_text("not json at all")
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "not readable JSON" in out


def test_verify_refuses_wrong_candidate_evidence(tmp_path, evidence, monkeypatch):
    """An artifact from another candidate cannot pass because its filename
    matches — this is the exact AC-4 scenario."""
    monkeypatch.setenv("GITHUB_SHA", "c" * 40)
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "wrong-candidate or mixed-attempt evidence" in out


def test_verify_refuses_a_stale_attempt_artifact(tmp_path, evidence, monkeypatch):
    """Re-running a failed run leaves attempt-1 artifacts behind; mixing them
    with attempt-2 evidence would judge nobody in particular."""
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "1")
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "wrong-candidate or mixed-attempt evidence" in out


def test_verify_refuses_an_unexpected_artifact_directory(tmp_path, evidence):
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    (tmp_path / "coverage-stray").mkdir()
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "coverage-stray" in out


def test_verify_refuses_an_artifact_speaking_for_another_producer(tmp_path, evidence):
    """A renamed/copied artifact directory cannot launder provenance: the
    manifest's producer name must match the name it was uploaded under."""
    artifact = _stamp_artifact(tmp_path, evidence, producer="coverage-actual")
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    # Re-upload it under a name the manifest does not claim.
    laundered = tmp_path / "coverage-x"
    artifact.rename(laundered)
    rc, out = _verify_inprocess(evidence, tmp_path, producers=("coverage-x",))
    assert rc == 1
    assert "cannot speak for another producer" in out


def test_verify_refuses_sources_outside_the_declared_roots(tmp_path, evidence):
    """Data measured outside MEASURED_ROOTS can never be scored by the diff
    gate; accepting it would be coverage the gate cannot read."""
    artifact = _stamp_artifact(
        tmp_path, evidence, source=("packages/maistro-future/src/maistro_future",)
    )
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "MEASURED_ROOTS" in out


def test_verify_refuses_an_incomplete_collector_identity(tmp_path, evidence):
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    rc, out = _verify_inprocess(evidence, tmp_path, candidate="")
    assert rc == 1
    assert "collector identity incomplete" in out


def test_verify_accepts_an_empty_base_on_a_push_event(tmp_path, evidence, monkeypatch):
    """A push has no merge base; the empty base stamp is correct there, not
    an incomplete identity. Every other field stays mandatory."""
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    monkeypatch.setenv("GITHUB_RUN_ID", IDENTITY["run-id"])
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", IDENTITY["run-attempt"])
    monkeypatch.setenv("GITHUB_WORKFLOW", IDENTITY["workflow"])
    monkeypatch.setenv("GITHUB_EVENT_NAME", IDENTITY["event"])
    monkeypatch.setenv("GITHUB_REF", IDENTITY["ref"])
    monkeypatch.setenv("COVERAGE_EVIDENCE_BASE", "")
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    rc, out = _verify_inprocess(evidence, tmp_path, base="")
    assert rc == 0
    assert "verified" in out


def test_stamp_refuses_to_ambiguate_existing_evidence(tmp_path, evidence, monkeypatch):
    """A second stamp with different content would make the artifact's
    provenance ambiguous — the manifest must be written once."""
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    artifact = _stamp_artifact(tmp_path, evidence)
    rc, out = _stamp_inprocess(evidence, artifact, suite=("a different suite --timeout=30 -q",))
    assert rc == 1
    assert "refusing to overwrite" in out


def test_stamp_records_the_toolchain_and_selection(tmp_path, evidence, monkeypatch):
    """AC-4's 'workflow/toolchain/config identities': the manifest names the
    producer, the candidate, the base, the run identity, and the exact
    selection the data came from."""
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    monkeypatch.setenv("GITHUB_RUN_ID", IDENTITY["run-id"])
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", IDENTITY["run-attempt"])
    monkeypatch.setenv("GITHUB_WORKFLOW", IDENTITY["workflow"])
    monkeypatch.setenv("GITHUB_EVENT_NAME", IDENTITY["event"])
    monkeypatch.setenv("GITHUB_REF", IDENTITY["ref"])
    monkeypatch.setenv("COVERAGE_EVIDENCE_BASE", IDENTITY["base"])
    artifact = _stamp_artifact(tmp_path, evidence)
    manifest = json.loads((artifact / "evidence.json").read_text())
    assert manifest["schema"] == "maistro.coverage-evidence/1"
    assert manifest["producer"] == "coverage-x"
    assert manifest["candidate"] == IDENTITY["candidate"]
    assert manifest["base"] == IDENTITY["base"]
    assert manifest["run_id"] == IDENTITY["run-id"]
    assert manifest["run_attempt"] == IDENTITY["run-attempt"]
    assert manifest["sources"] == ["scripts"]
    assert manifest["suites"] == ["tests/ --timeout=30 -q"]
    assert manifest["coverage"].startswith("Coverage.py")
    assert manifest["python"]


def test_verify_refuses_an_empty_suites_declaration(tmp_path, evidence, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    artifact = _stamp_artifact(tmp_path, evidence, suite=())
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "does not declare the suites it ran" in out


def test_verify_refuses_a_wrong_schema_manifest(tmp_path, evidence, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    artifact = _stamp_artifact(tmp_path, evidence)
    (artifact / ".coverage").write_bytes(_produce_datafile(tmp_path).read_bytes())
    (artifact / "evidence.json").write_text(json.dumps({"schema": "maistro.coverage-evidence/2"}))
    rc, out = _verify_inprocess(evidence, tmp_path)
    assert rc == 1
    assert "maistro.coverage-evidence/1 manifest" in out


def test_main_dispatches_the_stamp_subcommand(tmp_path, evidence, monkeypatch) -> None:
    monkeypatch.setenv("GITHUB_SHA", IDENTITY["candidate"])
    monkeypatch.setenv("GITHUB_RUN_ID", IDENTITY["run-id"])
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", IDENTITY["run-attempt"])
    monkeypatch.setenv("GITHUB_WORKFLOW", IDENTITY["workflow"])
    monkeypatch.setenv("GITHUB_EVENT_NAME", IDENTITY["event"])
    monkeypatch.setenv("GITHUB_REF", IDENTITY["ref"])
    monkeypatch.setenv("COVERAGE_EVIDENCE_BASE", IDENTITY["base"])
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "coverage-evidence.py",
            "stamp",
            "--producer",
            "coverage-x",
            "--source",
            "scripts",
            "--suite",
            "tests/ --timeout=30 -q",
            "--out",
            str(tmp_path / "evidence.json"),
        ],
    )
    assert evidence.main() == 0
