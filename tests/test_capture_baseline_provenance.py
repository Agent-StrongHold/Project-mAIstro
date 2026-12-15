"""Provenance capture is a real derivation, and hand-shaped rows are refused.

Issue #2884 AC-3: provenance is written by the capture tooling, not by hand.
These tests drive `scripts/capture-baseline-provenance.py` through its loaded
module on a synthetic repository (the same shape the drift gate's own suite
uses) so every refusal is exercised against a real git history, then close
with the production contract itself: the committed inventory must verify
against the real tree.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "capture-baseline-provenance.py"
DRIFT_GATE = ROOT / "scripts" / "check-stale-baselines.py"


@pytest.fixture(scope="module")
def adapter() -> ModuleType:
    spec = importlib.util.spec_from_file_location("capture_baseline_provenance", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["capture_baseline_provenance"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_capture_drift_gate_under_test", DRIFT_GATE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["_capture_drift_gate_under_test"] = module
    spec.loader.exec_module(module)
    return module


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A tiny repo with one source input and one generated ledger artifact."""
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "user.name", "Capture provenance test")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/input.py").write_text("version = 1\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial capture inputs")
    return tmp_path


def derived_bytes(root: Path) -> bytes:
    """The artifact's derivation: bind the source input's digest as JSON."""
    source = root / "src/input.py"
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    return (json.dumps({"source_digest": digest}, indent=2) + "\n").encode()


def write_artifact(root: Path, payload: bytes) -> None:
    (root / "oracle.json").write_bytes(payload)


def input_frontier(root: Path) -> str:
    return git(root, "log", "-1", "--format=%H", "--", "src/input.py")


def ledger_spec(adapter: ModuleType) -> Any:
    """A generated-ledger spec: capture rewrites bytes from the derivation.

    The return annotation is ``Any`` because the adapter is a module loaded
    at runtime from ``scripts/capture-baseline-provenance.py`` via importlib:
    static checkers cannot resolve its ``ArtifactSpec`` attribute, while the
    runtime contract and the tests below verify it directly.
    """

    def verify_content(root: Path) -> str | None:
        committed = json.loads((root / "oracle.json").read_text(encoding="utf-8"))
        produced = json.loads(derived_bytes(root).decode())
        return None if committed == produced else "oracle.json: bytes are not the derivation output"

    def rewrite(root: Path) -> None:
        (root / "oracle.json").write_bytes(derived_bytes(root))

    return adapter.ArtifactSpec(
        artifact="oracle.json",
        derivation_paths=("src/input.py",),
        verify_content=verify_content,
        rewrite=rewrite,
    )


def bound_spec(adapter: ModuleType) -> Any:
    """A bound-bytes spec like the golden manifest: never rewritten by capture."""

    def verify_content(root: Path) -> str | None:
        moved = (root / "oracle.json").read_bytes() != derived_bytes(root)
        return "bytes moved" if moved else None

    return adapter.ArtifactSpec(
        artifact="oracle.json",
        derivation_paths=("src/input.py",),
        verify_content=verify_content,
    )


def row_of(inventory: Path, artifact: str = "oracle.json") -> dict[str, Any]:
    document = json.loads(inventory.read_text(encoding="utf-8"))
    return next(row for row in document["artifacts"] if row["artifact"] == artifact)


def replace_row(inventory: Path, row: dict[str, Any]) -> None:
    document = json.loads(inventory.read_text(encoding="utf-8"))
    document["artifacts"] = [row]
    inventory.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def capture_and_commit(repo: Path, adapter: ModuleType) -> Path:
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "capture")
    inventory = repo / "inventory.json"
    adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter)})
    return inventory


def test_capture_records_what_the_derivation_produced(repo: Path, adapter: ModuleType) -> None:
    inventory = capture_and_commit(repo, adapter)
    assert adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter)}) == [
        "oracle.json"
    ]
    row = row_of(inventory)
    assert row["sha256"] == hashlib.sha256((repo / "oracle.json").read_bytes()).hexdigest()
    assert row["derived_from_commit"] == input_frontier(repo)
    assert row["derivation_paths"] == ["src/input.py"]


def test_capture_rewrites_generated_bytes_when_the_derivation_moves(
    repo: Path, adapter: ModuleType
) -> None:
    inventory = capture_and_commit(repo, adapter)
    (repo / "src/input.py").write_text("version = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "product moved")
    adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter)})
    row = row_of(inventory)
    assert row["sha256"] == hashlib.sha256(derived_bytes(repo)).hexdigest()
    assert row["derived_from_commit"] == input_frontier(repo)


def test_capture_refuses_to_repin_bytes_that_are_not_the_derivation_output(
    repo: Path, adapter: ModuleType
) -> None:
    """A bound-bytes artifact (golden-manifest shape) cannot be re-pinned over."""
    capture_and_commit(repo, adapter)
    (repo / "oracle.json").write_bytes(b'{"source_digest": "fabricated"}\n')
    with pytest.raises(adapter.CaptureError, match="bytes moved"):
        adapter.capture(repo, repo / "inventory.json", {"oracle.json": bound_spec(adapter)})
    # The refusal must not have touched the recorded provenance.
    assert (
        row_of(repo / "inventory.json")["sha256"] == hashlib.sha256(derived_bytes(repo)).hexdigest()
    )


def test_verify_passes_on_honest_state(repo: Path, adapter: ModuleType) -> None:
    inventory = capture_and_commit(repo, adapter)
    assert adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)}) == ["oracle.json"]


def test_verify_refuses_a_hand_edited_artifact_byte(repo: Path, adapter: ModuleType) -> None:
    inventory = capture_and_commit(repo, adapter)
    # Keep a digest consistent with the derivation but move the bytes: the
    # digest can no longer match both the file and what the derivation
    # produces, so neither check can be satisfied by editing one side.
    (repo / "oracle.json").write_text(json.dumps({"source_digest": "0" * 64}, indent=2) + "\n")
    row = row_of(inventory)
    row["sha256"] = hashlib.sha256(derived_bytes(repo)).hexdigest()
    replace_row(inventory, row)
    with pytest.raises(adapter.CaptureError, match=r"derivation output|digest mismatch"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_a_hand_edited_digest(repo: Path, adapter: ModuleType) -> None:
    inventory = capture_and_commit(repo, adapter)
    row = row_of(inventory)
    row["sha256"] = "0" * 64
    replace_row(inventory, row)
    with pytest.raises(adapter.CaptureError, match="artifact digest mismatch"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_a_hand_pinned_commit(repo: Path, adapter: ModuleType) -> None:
    """Bumping derived_from_commit past the frontier is the staleness silencer."""
    inventory = capture_and_commit(repo, adapter)
    row = row_of(inventory)
    assert row["derived_from_commit"] == input_frontier(repo)
    row["derived_from_commit"] = git(repo, "rev-parse", "HEAD")  # hand pin: not the frontier
    replace_row(inventory, row)
    with pytest.raises(adapter.CaptureError, match="derivation frontier"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_derivation_paths_that_differ_from_the_declared_inputs(
    repo: Path, adapter: ModuleType
) -> None:
    inventory = capture_and_commit(repo, adapter)
    row = row_of(inventory)
    row["derivation_paths"] = ["src"]
    replace_row(inventory, row)
    with pytest.raises(adapter.CaptureError, match="declared capture inputs"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_an_artifact_missing_from_the_inventory(
    repo: Path, adapter: ModuleType
) -> None:
    capture_and_commit(repo, adapter)
    empty = repo / "empty-inventory.json"
    empty.write_text(json.dumps({"schema_version": 1, "artifacts": []}))
    with pytest.raises(adapter.CaptureError, match="not registered"):
        adapter.verify(repo, empty, {"oracle.json": ledger_spec(adapter)})


def test_moved_input_requires_recapture_then_capture_resolves_it(
    repo: Path, adapter: ModuleType
) -> None:
    """The full AC-5-shaped loop on the capture side: stale row refuses, a
    real re-capture (not a hand re-pin) restores the verified state."""
    inventory = capture_and_commit(repo, adapter)
    (repo / "src/input.py").write_text("version = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "product moved")
    with pytest.raises(adapter.CaptureError, match=r"derivation frontier|stale since"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})
    adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter)})
    assert adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)}) == ["oracle.json"]


# Both production-contract tests below walk the whole production tree:
# `verify()` re-derives the reachability baseline over all 1633 modules, and
# the CLI test runs the same verification again inside a subprocess on top.
# Measured at ~19s and ~16s untraced against the suite's 30s default; the
# 2026-12-15 merge-queue run (49487833990, job 152346819313) reded the
# in-process one at >30s on a slower runner, so the margin is stated here
# rather than rediscovered per runner. Same shape as
# test_check_reachability.py::180 and test_check_execution_lifecycles.py::180.
# The assertions are untouched — this widens only the latency bound.
@pytest.mark.timeout(180)
def test_the_registered_production_inventory_verifies(adapter: ModuleType) -> None:
    """The CI contract, in test form: the committed inventory is real.

    Every registered artifact reproduces its derivation against the current
    tree and carries the provenance a real capture wrote. This is the test
    that goes red when a derivation input moves without a re-baseline.
    """
    assert sorted(adapter.verify(ROOT, adapter.DEFAULT_INVENTORY, adapter.SPECS)) == sorted(
        adapter.SPECS
    )


@pytest.mark.timeout(180)
def test_cli_verify_mode_is_green_on_the_production_tree() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--mode", "verify"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "verified:" in result.stdout


def test_cli_refuses_an_unknown_artifact(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--mode",
            "verify",
            "--root",
            str(tmp_path),
            "--only",
            "nope",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "unknown artifact" in result.stdout


# --- in-process coverage of the drift gate's validation surface ---
# The gate's own suite drives it through the CLI in subprocesses, which the
# coverage producer cannot see; these exercise the same checks in-process so
# the gate's changed lines are measured (scripts/ is a measured root).


def committed_row(repo: Path, *, sha: str | None = None) -> dict[str, Any]:
    """A well-formed row over the repo's committed artifact and source."""
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "initial capture inputs")
    return {
        "artifact": "oracle.json",
        "derived_from_commit": git(repo, "rev-parse", "HEAD"),
        "derivation_paths": ["src/input.py"],
        "sha256": sha or hashlib.sha256((repo / "oracle.json").read_bytes()).hexdigest(),
    }


def test_gate_git_failure_is_refused(repo: Path, gate: ModuleType) -> None:
    with pytest.raises(gate.BaselineError, match="git cat-file"):
        gate.git(repo, "cat-file", "-e", "deadbeef".ljust(40, "0") + "^{commit}")


@pytest.mark.parametrize(
    "value", ["", 5, "back\\slash", "/absolute", "../up", ".", "a//b", "trail/"]
)
def test_gate_relative_path_rejects_malformed_values(gate: ModuleType, value: object) -> None:
    with pytest.raises(gate.BaselineError, match="invalid repository path"):
        gate.relative_path(value)


def test_gate_check_artifact_rejects_malformed_rows(repo: Path, gate: ModuleType) -> None:
    row = committed_row(repo)
    with pytest.raises(gate.BaselineError, match="must name artifact"):
        gate.check_artifact(repo, {**row, "extra": 1})
    with pytest.raises(gate.BaselineError, match="must be a full commit SHA"):
        gate.check_artifact(repo, {**row, "derived_from_commit": "HEAD"})
    with pytest.raises(gate.BaselineError, match="derivation_paths must be nonempty"):
        gate.check_artifact(repo, {**row, "derivation_paths": []})
    with pytest.raises(gate.BaselineError, match="duplicate derivation paths"):
        gate.check_artifact(repo, {**row, "derivation_paths": ["src/input.py", "src/input.py"]})
    with pytest.raises(gate.BaselineError, match="missing artifact or path escapes repository"):
        gate.check_artifact(repo, {**row, "artifact": "ghost.json"})
    with pytest.raises(gate.BaselineError, match="sha256 must be a full lowercase digest"):
        gate.check_artifact(repo, {**row, "sha256": "0" * 63})
    with pytest.raises(gate.BaselineError, match="artifact digest mismatch"):
        gate.check_artifact(repo, {**row, "sha256": "0" * 64})


def test_gate_check_inventory_rejects_malformed_documents(repo: Path, gate: ModuleType) -> None:
    row = committed_row(repo)
    inventory = repo / "inventory.json"
    bad_documents = [
        {"schema_version": "1", "artifacts": [row]},
        {"schema_version": 2, "artifacts": [row]},
        {"schema_version": 1},
        {"schema_version": 1, "artifacts": []},
        {"schema_version": 1, "artifacts": [row], "extra": True},
    ]
    for document in bad_documents:
        inventory.write_text(json.dumps(document))
        with pytest.raises(gate.BaselineError, match="schema_version 1 and a nonempty"):
            gate.check_inventory(repo, inventory)
    inventory.write_text(json.dumps({"schema_version": 1, "artifacts": [row, row]}))
    with pytest.raises(gate.BaselineError, match="duplicate artifact"):
        gate.check_inventory(repo, inventory)
    inventory.write_text(json.dumps({"schema_version": 1, "artifacts": [row]}))
    assert gate.check_inventory(repo, inventory) == 1


def test_gate_main_reports_success_and_failure(
    repo: Path,
    gate: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    row = committed_row(repo)
    inventory = repo / "inventory.json"
    inventory.write_text(json.dumps({"schema_version": 1, "artifacts": [row]}))
    monkeypatch.setattr(
        sys,
        "argv",
        ["check-stale-baselines.py", "--root", str(repo), "--inventory", str(inventory)],
    )
    assert gate.main() == 0
    assert "1 artifact(s)" in capsys.readouterr().out
    (repo / "src/input.py").write_text("version = 2\n")  # unstaged drift
    assert gate.main() == 1
    assert "stale since" in capsys.readouterr().err


# --- in-process coverage of the adapter's derivation comparators ---
# The real walk and scan refuse synthetic roots by design (fail-closed source
# validation), so the comparison and rewrite logic is exercised against
# controlled derivations; the real wiring is covered by the production-tree
# tests above and the CI step.


def test_adapter_load_refuses_a_module_that_raises(tmp_path: Path, adapter: ModuleType) -> None:
    broken = tmp_path / "broken.py"
    broken.write_text("raise RuntimeError('broken on purpose')\n")
    # The module's own failure propagates (after its cache entry is dropped);
    # CaptureError is reserved for refusals this tool itself decides.
    with pytest.raises(RuntimeError, match="broken on purpose"):
        adapter._load(broken, "_broken_capture_module")


def test_adapter_git_failure_is_refused(tmp_path: Path, adapter: ModuleType) -> None:
    with pytest.raises(adapter.CaptureError, match="git status"):
        adapter.git(tmp_path, "status")


def manifest_root(tmp_path: Path, fixtures: list[dict[str, object]]) -> Path:
    root = tmp_path / "golden"
    (root / "tests" / "golden_baselines").mkdir(parents=True)
    (root / "tests" / "golden_baselines" / "manifest.json").write_text(
        json.dumps({"fixtures": fixtures})
    )
    return root


def test_adapter_golden_manifest_refuses_malformed_and_moved_fixtures(
    tmp_path: Path, adapter: ModuleType
) -> None:
    empty = manifest_root(tmp_path / "a", [])
    assert "records no fixtures" in adapter._verify_golden_manifest(empty)
    missing = manifest_root(tmp_path / "b", [{"path": "fixtures/v2/ghost.json", "sha256": "0"}])
    assert "fixture missing" in adapter._verify_golden_manifest(missing)
    moved = manifest_root(tmp_path / "c", [{"path": "fixtures/v2/real.json", "sha256": "0" * 64}])
    fixture = moved / "tests" / "golden_baselines" / "fixtures" / "v2" / "real.json"
    fixture.parent.mkdir(parents=True)
    fixture.write_text("captured bytes\n")
    assert "no longer match the recorded digest" in adapter._verify_golden_manifest(moved)
    manifest_path = moved / "tests" / "golden_baselines" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["fixtures"][0]["sha256"] = hashlib.sha256(fixture.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    assert adapter._verify_golden_manifest(moved) is None


def _patch_walk(monkeypatch: pytest.MonkeyPatch, unreachable: list[str], total: int) -> None:
    monkeypatch.setattr(
        "capture_baseline_provenance._walk_unreachable",
        lambda root: (sorted(unreachable), f"{total} production modules"),
    )


def baseline_root(tmp_path: Path, unreachable: list[str], generated_from: str) -> Path:
    root = tmp_path / "reach"
    (root / "quality").mkdir(parents=True)
    (root / "quality" / "reachability-baseline.json").write_text(
        json.dumps(
            {
                "_comment": "reviewed text",
                "_generated_from": generated_from,
                "unreachable": unreachable,
            },
            indent=2,
        )
        + "\n"
    )
    return root


def test_adapter_reachability_verify_refuses_set_and_count_drift(
    tmp_path: Path, adapter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = baseline_root(tmp_path, ["maistro.committed"], "5 production modules")
    _patch_walk(monkeypatch, ["maistro.walk"], 5)
    failure = adapter._verify_reachability_baseline(root)
    assert "unreachable set is not the walk output" in failure
    _patch_walk(monkeypatch, ["maistro.committed"], 6)
    failure = adapter._verify_reachability_baseline(root)
    assert "_generated_from" in failure
    _patch_walk(monkeypatch, ["maistro.committed"], 5)
    assert adapter._verify_reachability_baseline(root) is None


def test_adapter_reachability_capture_rewrites_the_generated_half(
    tmp_path: Path, adapter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = baseline_root(tmp_path, ["maistro.committed"], "5 production modules")
    _patch_walk(monkeypatch, ["maistro.walk"], 6)
    adapter._capture_reachability_baseline(root)
    document = json.loads((root / "quality" / "reachability-baseline.json").read_text())
    assert document["unreachable"] == ["maistro.walk"]
    assert document["_generated_from"] == "6 production modules"
    assert document["_comment"] == "reviewed text"  # editorial content preserved


def test_adapter_capture_leaves_bytes_untouched_when_the_derivation_matches(
    tmp_path: Path, adapter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A matching re-derivation is not a rewrite: reviewed content keeps its bytes."""
    reach = baseline_root(tmp_path / "r", ["maistro.committed"], "5 production modules")
    before = (reach / "quality" / "reachability-baseline.json").read_bytes()
    _patch_walk(monkeypatch, ["maistro.committed"], 5)
    adapter._capture_reachability_baseline(reach)
    assert (reach / "quality" / "reachability-baseline.json").read_bytes() == before
    egress = egress_root(tmp_path / "e", ["maistro.scan"])
    before = (egress / "quality" / "model-egress.json").read_bytes()
    _patch_egress_load(monkeypatch, {"maistro.scan"})
    adapter._capture_model_egress(egress)
    assert (egress / "quality" / "model-egress.json").read_bytes() == before


def _patch_egress_load(monkeypatch: pytest.MonkeyPatch, found: set[str]) -> None:
    monkeypatch.setattr(
        "capture_baseline_provenance._load",
        lambda path, name: SimpleNamespace(discover=lambda: set(found)),
    )


def egress_root(tmp_path: Path, modules: list[str]) -> Path:
    root = tmp_path / "egress"
    (root / "quality").mkdir(parents=True)
    (root / "quality" / "model-egress.json").write_text(
        json.dumps(
            {"_comment": "reviewed text", "modules": modules, "metric_definition_version": 2},
            indent=2,
        )
        + "\n"
    )
    return root


def test_adapter_egress_verify_refuses_drift_and_capture_rewrites(
    tmp_path: Path, adapter: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = egress_root(tmp_path, ["maistro.committed"])
    _patch_egress_load(monkeypatch, {"maistro.scan"})
    failure = adapter._verify_model_egress(root)
    assert "modules list is not the scan output" in failure
    adapter._capture_model_egress(root)
    document = json.loads((root / "quality" / "model-egress.json").read_text())
    assert document["modules"] == ["maistro.scan"]
    assert document["metric_definition_version"] == 2  # editorial content preserved
    assert adapter._verify_model_egress(root) is None


def test_adapter_frontier_refuses_inputs_with_no_history(repo: Path, adapter: ModuleType) -> None:
    git(repo, "rev-parse", "HEAD")  # repo has commits, but not over this path
    with pytest.raises(adapter.CaptureError, match="no commit ever touched"):
        adapter._frontier(repo, ("never/committed.py",))


def test_adapter_capture_refuses_a_missing_artifact(repo: Path, adapter: ModuleType) -> None:
    spec = adapter.ArtifactSpec(
        artifact="ghost.json",
        derivation_paths=("src/input.py",),
        verify_content=lambda root: None,
    )
    with pytest.raises(adapter.CaptureError, match="artifact missing"):
        adapter.capture(repo, repo / "inventory.json", {"ghost.json": spec})


def test_adapter_capture_refuses_a_malformed_inventory(repo: Path, adapter: ModuleType) -> None:
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "capture")
    malformed = repo / "inventory.json"
    malformed.write_text(json.dumps({"schema_version": 1, "artifacts": [], "surprise": True}))
    with pytest.raises(adapter.CaptureError, match="not a stale-baseline inventory document"):
        adapter.capture(repo, malformed, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_bytes_that_are_not_the_output_even_with_a_consistent_digest(
    repo: Path, adapter: ModuleType
) -> None:
    """Editing the bytes AND the recorded digest together still fails: the
    digest only binds the file to itself, the content check binds both to the
    derivation."""
    inventory = capture_and_commit(repo, adapter)
    row = row_of(inventory)
    (repo / "oracle.json").write_text(json.dumps({"source_digest": "fabricated"}, indent=2) + "\n")
    row["sha256"] = hashlib.sha256((repo / "oracle.json").read_bytes()).hexdigest()
    replace_row(inventory, row)
    with pytest.raises(adapter.CaptureError, match="not the derivation output"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_adapter_main_capture_and_error_paths(
    repo: Path,
    adapter: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "capture")
    inventory = repo / "inventory.json"
    monkeypatch.setattr(adapter, "SPECS", {"oracle.json": ledger_spec(adapter)})
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "capture-baseline-provenance.py",
            "--root",
            str(repo),
            "--inventory",
            str(inventory),
            "--mode",
            "capture",
        ],
    )
    assert adapter.main() == 0
    assert "captured: oracle.json" in capsys.readouterr().out
    missing = repo / "absent.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "capture-baseline-provenance.py",
            "--root",
            str(repo),
            "--inventory",
            str(missing),
            "--mode",
            "verify",
        ],
    )
    assert adapter.main() == 1
    assert "does not exist" in capsys.readouterr().out
    failing = adapter.ArtifactSpec(
        artifact="oracle.json",
        derivation_paths=("src/input.py",),
        verify_content=lambda root: "derivation moved",
    )
    monkeypatch.setattr(adapter, "SPECS", {"oracle.json": failing})
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "capture-baseline-provenance.py",
            "--root",
            str(repo),
            "--inventory",
            str(inventory),
            "--mode",
            "capture",
        ],
    )
    assert adapter.main() == 1
    assert "derivation moved" in capsys.readouterr().err
    monkeypatch.setattr(adapter, "SPECS", {"oracle.json": ledger_spec(adapter)})
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "capture-baseline-provenance.py",
            "--root",
            str(repo),
            "--inventory",
            str(inventory),
            "--mode",
            "verify",
        ],
    )
    assert adapter.main() == 0
    assert "verified: oracle.json" in capsys.readouterr().out
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "capture-baseline-provenance.py",
            "--root",
            str(repo),
            "--inventory",
            str(inventory),
            "--mode",
            "verify",
            "--only",
            "nope",
        ],
    )
    assert adapter.main() == 2
    assert "unknown artifact" in capsys.readouterr().out
