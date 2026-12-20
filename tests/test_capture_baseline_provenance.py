"""Provenance capture is a real derivation, and hand-shaped rows are refused.

Issue #2884 AC-3: provenance is written by the capture tooling, not by hand.
These tests drive `scripts/capture-baseline-provenance.py` through its loaded
module on a synthetic repository (the same shape the drift gate's own suite
uses) so every refusal is exercised against a real git index and working
tree, including the squash-merge shape a merge queue produces, then close
with the production contract itself: the committed inventory must verify
against the real tree.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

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
def repo(tmp_path: Path):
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


def inputs_digest_of(root: Path, files: list[str]) -> str:
    """The documented inputs digest, written out independently of the gate."""
    digest = hashlib.sha256()
    for name in sorted(files, key=lambda path: path.encode("utf-8")):
        content = hashlib.sha256((root / name).read_bytes()).hexdigest()
        digest.update(name.encode("utf-8") + b"\0" + content.encode("ascii") + b"\n")
    return digest.hexdigest()


def ledger_spec(
    adapter: ModuleType, paths: tuple[str, ...] = ("src/input.py",)
) -> ModuleType.ArtifactSpec:
    """A generated-ledger spec: capture rewrites bytes from the derivation."""

    def verify_content(root: Path) -> str | None:
        committed = json.loads((root / "oracle.json").read_text(encoding="utf-8"))
        produced = json.loads(derived_bytes(root).decode())
        return None if committed == produced else "oracle.json: bytes are not the derivation output"

    def rewrite(root: Path) -> None:
        (root / "oracle.json").write_bytes(derived_bytes(root))

    return adapter.ArtifactSpec(
        artifact="oracle.json",
        derivation_paths=paths,
        verify_content=verify_content,
        rewrite=rewrite,
    )


def bound_spec(adapter: ModuleType) -> ModuleType.ArtifactSpec:
    """A bound-bytes spec like the golden manifest: never rewritten by capture."""

    def verify_content(root: Path) -> str | None:
        moved = (root / "oracle.json").read_bytes() != derived_bytes(root)
        return "bytes moved" if moved else None

    return adapter.ArtifactSpec(
        artifact="oracle.json",
        derivation_paths=("src/input.py",),
        verify_content=verify_content,
    )


def row_of(inventory: Path, artifact: str = "oracle.json") -> dict:
    document = json.loads(inventory.read_text(encoding="utf-8"))
    return next(row for row in document["artifacts"] if row["artifact"] == artifact)


def replace_row(inventory: Path, row: dict) -> None:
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


def test_capture_records_what_the_derivation_produced(repo, adapter):
    inventory = capture_and_commit(repo, adapter)
    assert adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter)}) == [
        "oracle.json"
    ]
    row = row_of(inventory)
    assert row["sha256"] == hashlib.sha256((repo / "oracle.json").read_bytes()).hexdigest()
    assert row["inputs_sha256"] == inputs_digest_of(repo, ["src/input.py"])
    assert row["derivation_paths"] == ["src/input.py"]
    assert list(row) == ["artifact", "derivation_paths", "inputs_sha256", "sha256"]
    assert json.loads(inventory.read_text())["schema_version"] == 2


def test_capture_rewrites_generated_bytes_when_the_derivation_moves(repo, adapter):
    inventory = capture_and_commit(repo, adapter)
    (repo / "src/input.py").write_text("version = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "product moved")
    adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter)})
    row = row_of(inventory)
    assert row["sha256"] == hashlib.sha256(derived_bytes(repo)).hexdigest()
    assert row["inputs_sha256"] == inputs_digest_of(repo, ["src/input.py"])


def test_capture_refuses_to_repin_bytes_that_are_not_the_derivation_output(repo, adapter):
    """A bound-bytes artifact (golden-manifest shape) cannot be re-pinned over."""
    capture_and_commit(repo, adapter)
    (repo / "oracle.json").write_bytes(b'{"source_digest": "fabricated"}\n')
    with pytest.raises(adapter.CaptureError, match="bytes moved"):
        adapter.capture(repo, repo / "inventory.json", {"oracle.json": bound_spec(adapter)})
    # The refusal must not have touched the recorded provenance.
    assert (
        row_of(repo / "inventory.json")["sha256"] == hashlib.sha256(derived_bytes(repo)).hexdigest()
    )


def test_verify_passes_on_honest_state(repo, adapter):
    inventory = capture_and_commit(repo, adapter)
    assert adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)}) == ["oracle.json"]


def test_verify_refuses_a_hand_edited_artifact_byte(repo, adapter):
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


def test_verify_refuses_a_hand_edited_digest(repo, adapter):
    inventory = capture_and_commit(repo, adapter)
    row = row_of(inventory)
    row["sha256"] = "0" * 64
    replace_row(inventory, row)
    with pytest.raises(adapter.CaptureError, match="artifact digest mismatch"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_a_hand_pinned_inputs_digest(repo, gate, adapter):
    """Re-pinning inputs_sha256 to anything but the capture's digest is refused."""
    inventory = capture_and_commit(repo, adapter)
    row = row_of(inventory)
    last = row["inputs_sha256"][-1]
    row["inputs_sha256"] = row["inputs_sha256"][:-1] + ("0" if last != "0" else "1")
    replace_row(inventory, row)
    with pytest.raises(gate.BaselineError, match="derivation inputs changed since the capture"):
        gate.check_inventory(repo, inventory)
    with pytest.raises(adapter.CaptureError, match="derivation inputs changed since the capture"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_derivation_paths_that_differ_from_the_declared_inputs(repo, adapter):
    inventory = capture_and_commit(repo, adapter)
    row = row_of(inventory)
    row["derivation_paths"] = ["src"]
    replace_row(inventory, row)
    with pytest.raises(adapter.CaptureError, match="declared capture inputs"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_an_artifact_missing_from_the_inventory(repo, adapter):
    capture_and_commit(repo, adapter)
    empty = repo / "empty-inventory.json"
    empty.write_text(json.dumps({"schema_version": 2, "artifacts": []}))
    with pytest.raises(adapter.CaptureError, match="not registered"):
        adapter.verify(repo, empty, {"oracle.json": ledger_spec(adapter)})


def test_moved_input_requires_recapture_then_capture_resolves_it(repo, adapter):
    """The full AC-5-shaped loop on the capture side: stale row refuses, a
    real re-capture (not a hand re-pin) restores the verified state."""
    inventory = capture_and_commit(repo, adapter)
    (repo / "src/input.py").write_text("version = 2\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "product moved")
    with pytest.raises(adapter.CaptureError, match="derivation inputs changed since the capture"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)})
    adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter)})
    assert adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter)}) == ["oracle.json"]


# --- content-digest provenance: squash safety, drift, hand edits, algorithm ---


@pytest.fixture
def captured_dir(repo, adapter):
    """`src` as a directory input with two tracked files, captured and committed."""
    (repo / "src/helper.py").write_text("helper = 1\n")
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "src", "oracle.json")
    inventory = repo / "inventory.json"
    adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter, ("src",))})
    git(repo, "add", "inventory.json")
    git(repo, "commit", "-qm", "trunk capture")
    return repo, inventory


def assert_both_pass(root: Path, gate: ModuleType, adapter: ModuleType, spec) -> None:
    inventory = root / "inventory.json"
    assert gate.check_inventory(root, inventory) == 1
    assert adapter.verify(root, inventory, {"oracle.json": spec}) == ["oracle.json"]


def assert_both_refuse(root: Path, gate: ModuleType, adapter: ModuleType, spec, match: str) -> None:
    inventory = root / "inventory.json"
    with pytest.raises(gate.BaselineError, match=match):
        gate.check_inventory(root, inventory)
    with pytest.raises(adapter.CaptureError, match=match):
        adapter.verify(root, inventory, {"oracle.json": spec})


def test_squash_merged_recapture_verifies_without_the_branch_commit(
    captured_dir, gate, adapter, tmp_path_factory
):
    """The merge-queue shape: one parent, carrying the branch tip's tree.

    The branch commit that ran the capture is not in the squashed history, and
    a checkout may hold only HEAD; neither gate may need either commit.
    """
    repo, inventory = captured_dir
    spec = ledger_spec(adapter, ("src",))
    trunk = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-qb", "feature")
    (repo / "src/helper.py").write_text("helper = 2\n")
    adapter.capture(repo, inventory, {"oracle.json": spec})
    git(repo, "commit", "-qam", "edit an input and re-capture")
    branch = git(repo, "rev-parse", "HEAD")
    squash = git(repo, "commit-tree", f"{branch}^{{tree}}", "-p", trunk, "-m", "squash")
    git(repo, "update-ref", "refs/heads/trunk", squash)
    assert trunk not in inventory.read_text() and branch not in inventory.read_text()

    queue = tmp_path_factory.mktemp("queue")
    git(queue, "clone", "-q", "--single-branch", "--branch", "trunk", repo.as_uri(), ".")
    assert git(queue, "log", "-1", "--format=%P") == trunk
    absent = subprocess.run(
        ["git", "-C", str(queue), "cat-file", "-e", f"{branch}^{{commit}}"], capture_output=True
    )
    assert absent.returncode != 0
    assert_both_pass(queue, gate, adapter, spec)

    solo = tmp_path_factory.mktemp("solo")
    git(solo, "clone", "-q", "--depth", "1", "--branch", "trunk", repo.as_uri(), ".")
    assert git(solo, "rev-list", "--all", "--count") == "1"
    assert_both_pass(solo, gate, adapter, spec)


def _move_inputs(repo: Path, state: str) -> None:
    helper = repo / "src/helper.py"
    if state in {"edited", "edited-committed"}:
        helper.write_text("helper = 2\n")
        if state == "edited-committed":
            git(repo, "commit", "-qam", "input moved")
    elif state == "deleted":
        helper.unlink()
    elif state == "git-rm":
        git(repo, "rm", "-q", "src/helper.py")
    elif state == "renamed":
        # Same sort position, so only the path itself can tell the trees apart.
        git(repo, "mv", "src/helper.py", "src/helper_renamed.py")
    elif state == "symlink":
        (repo / "src/link.py").symlink_to("helper.py")
        git(repo, "add", "src/link.py")
    else:
        (repo / "src/new.py").write_text("new input\n")
        if state == "new-tracked":
            git(repo, "add", "src/new.py")
        if state == "ignored":
            (repo / ".gitignore").write_text("src/new.py\n")


@pytest.mark.parametrize(
    ("state", "match"),
    [
        ("edited", "oracle.json: derivation inputs changed since the capture"),
        ("edited-committed", "oracle.json: derivation inputs changed since the capture"),
        ("deleted", "src/helper.py is missing, a symlink, or not a regular file"),
        ("git-rm", "derivation inputs changed since the capture"),
        ("renamed", "derivation inputs changed since the capture"),
        ("new-tracked", "derivation inputs changed since the capture"),
        ("untracked", "untracked files under derivation paths: src/new.py"),
        ("ignored", "untracked files under derivation paths: src/new.py"),
        ("symlink", "src/link.py is missing, a symlink, or not a regular file"),
    ],
)
def test_moved_directory_inputs_fail_the_gate_and_verify(captured_dir, gate, adapter, state, match):
    repo, _ = captured_dir
    _move_inputs(repo, state)
    assert_both_refuse(repo, gate, adapter, ledger_spec(adapter, ("src",)), match)


def test_restored_unrelated_and_mode_only_changes_pass(captured_dir, gate, adapter):
    repo, _ = captured_dir
    spec = ledger_spec(adapter, ("src",))
    (repo / "src/helper.py").write_text("helper = 2\n")
    assert_both_refuse(repo, gate, adapter, spec, "derivation inputs changed")
    (repo / "src/helper.py").write_text("helper = 1\n")
    (repo / "unrelated.txt").write_text("not an input\n")
    git(repo, "add", "unrelated.txt")
    (repo / "src/helper.py").chmod(0o755)
    git(repo, "commit", "-qam", "unrelated and mode-only")
    assert git(repo, "ls-files", "-s", "src/helper.py").startswith("100755")
    assert_both_pass(repo, gate, adapter, spec)


def test_verify_refuses_reordered_derivation_paths_the_gate_cannot_see(repo, gate, adapter):
    """The inputs digest ignores declaration order; the captured row does not."""
    (repo / "src/helper.py").write_text("helper = 1\n")
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "src", "oracle.json")
    inventory = repo / "inventory.json"
    spec = ledger_spec(adapter, ("src/input.py", "src/helper.py"))
    adapter.capture(repo, inventory, {"oracle.json": spec})
    row = row_of(inventory)
    row["derivation_paths"] = ["src/helper.py", "src/input.py"]
    replace_row(inventory, row)
    assert gate.check_inventory(repo, inventory) == 1
    with pytest.raises(adapter.CaptureError, match=r"derivation_paths is not what a capture"):
        adapter.verify(repo, inventory, {"oracle.json": spec})


@pytest.mark.parametrize(
    ("edit", "match"),
    [
        ({"derived_from_commit": "0" * 40}, "must name exactly artifact"),
        ({"inputs_sha256": None}, "must name exactly artifact"),
        ({"inputs_sha256": "0" * 63}, "inputs_sha256 must be a full lowercase digest"),
        ({"sha256": "0" * 64}, "artifact digest mismatch"),
    ],
)
def test_verify_refuses_hand_edited_rows(captured_dir, adapter, edit, match):
    repo, inventory = captured_dir
    row = {**row_of(inventory), **edit}
    replace_row(inventory, {key: value for key, value in row.items() if value is not None})
    with pytest.raises(adapter.CaptureError, match=match):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter, ("src",))})


@pytest.mark.parametrize("version", [1, "2", True, 3])
def test_verify_refuses_any_schema_but_2(captured_dir, adapter, version):
    repo, inventory = captured_dir
    document = json.loads(inventory.read_text())
    inventory.write_text(json.dumps({**document, "schema_version": version}))
    with pytest.raises(adapter.CaptureError, match=r"schema_version is .*--mode capture"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter, ("src",))})


def test_verify_refuses_a_document_that_is_not_an_object(captured_dir, adapter):
    repo, inventory = captured_dir
    inventory.write_text("[]")
    with pytest.raises(adapter.CaptureError, match="not a stale-baseline inventory document"):
        adapter.verify(repo, inventory, {"oracle.json": ledger_spec(adapter, ("src",))})


def test_inputs_digest_algorithm_is_locked(tmp_path, gate):
    """Byte-order of UTF-8 paths, `path NUL hex LF` per file, each file once."""
    git(tmp_path, "init", "-q")
    files = {"B.txt": b"beta\n", "a/x.txt": b"alpha\n", "\u00e9.txt": b"accent\n"}
    for name, content in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(content)
    git(tmp_path, "add", *files)

    def entry(path: bytes, content: bytes) -> bytes:
        return path + b"\0" + hashlib.sha256(content).hexdigest().encode("ascii") + b"\n"

    expected = hashlib.sha256(
        entry(b"B.txt", b"beta\n")
        + entry(b"a/x.txt", b"alpha\n")
        + entry(b"\xc3\xa9.txt", b"accent\n")
    ).hexdigest()
    assert expected == "464aa63148bf11fcec55dcca5c5b57fffdd98cad18af63db7499cdce34335769"
    assert gate.inputs_digest(tmp_path, ["\u00e9.txt", "a", "B.txt"]) == expected
    assert gate.inputs_digest(tmp_path, ["B.txt", "a", "\u00e9.txt"]) == expected
    assert gate.inputs_digest(tmp_path, ["a", "a/x.txt", "B.txt", "\u00e9.txt"]) == expected


def test_capture_is_byte_identical_when_rerun(captured_dir, adapter):
    repo, inventory = captured_dir
    first = inventory.read_bytes()
    adapter.capture(repo, inventory, {"oracle.json": ledger_spec(adapter, ("src",))})
    assert inventory.read_bytes() == first


def test_full_capture_repairs_a_schema_1_inventory_and_a_filtered_one_refuses(
    captured_dir, gate, adapter
):
    repo, inventory = captured_dir
    spec = {"oracle.json": ledger_spec(adapter, ("src",))}
    legacy = {
        "schema_version": 1,
        "artifacts": [
            {
                "artifact": "oracle.json",
                "derived_from_commit": git(repo, "rev-parse", "HEAD"),
                "derivation_paths": ["src"],
                "sha256": row_of(inventory)["sha256"],
            }
        ],
    }
    inventory.write_text(json.dumps(legacy, indent=2) + "\n")
    with pytest.raises(gate.BaselineError, match="schema_version 1"):
        gate.check_inventory(repo, inventory)
    with pytest.raises(adapter.CaptureError, match="without --only"):
        adapter.capture(repo, inventory, spec, only="oracle.json")
    assert json.loads(inventory.read_text()) == legacy
    assert adapter.capture(repo, inventory, spec) == ["oracle.json"]
    assert json.loads(inventory.read_text())["schema_version"] == 2
    assert "derived_from_commit" not in row_of(inventory)
    assert_both_pass(repo, gate, adapter, spec["oracle.json"])


def test_filtered_capture_rewrites_one_row_and_keeps_the_others(captured_dir, adapter):
    repo, inventory = captured_dir
    (repo / "second.json").write_text("{}\n")
    git(repo, "add", "second.json")
    specs = {
        "oracle.json": ledger_spec(adapter, ("src",)),
        "second.json": adapter.ArtifactSpec(
            artifact="second.json",
            derivation_paths=("src/input.py",),
            verify_content=lambda root: None,
        ),
    }
    adapter.capture(repo, inventory, specs)
    second = row_of(inventory, "second.json")
    (repo / "src/helper.py").write_text("helper = 2\n")
    assert adapter.capture(repo, inventory, specs, only="oracle.json") == ["oracle.json"]
    assert row_of(inventory, "second.json") == second
    assert row_of(inventory)["inputs_sha256"] == inputs_digest_of(
        repo, ["src/helper.py", "src/input.py"]
    )
    assert sorted(adapter.verify(repo, inventory, specs)) == ["oracle.json", "second.json"]


# Both full-derivation tests below re-derive the entire committed production
# inventory against the current tree (every locked oracle, baseline and
# classification list), so their wall-clock cost is the derivation's, not a
# characterization artifact: 14-17s untraced on a workstation, and 15-40s
# under the coverage producer's `--source=scripts` tracing (measured
# 2026-12-15: 40.7s and 15.5s). Against the producer's 30s pytest-timeout
# default the margin is stated here rather than discovered when a slower or
# loaded runner turns it into an intermittent red — which is how the coverage
# gate failed on run 49481656886 (job 152326370148: "Timeout (>30.0s) from
# pytest-timeout" on test_the_registered_production_inventory_verifies,
# starving the coverage-gate job) while ci.yml's no-tracer `test` job passed
# the same commit. Same pattern as
# tests/test_credential_authority.py::test_reachable_credential_surfaces_...
@pytest.mark.timeout(120)
def test_the_registered_production_inventory_verifies(adapter):
    """The CI contract, in test form: the committed inventory is real.

    Every registered artifact reproduces its derivation against the current
    tree and carries the provenance a real capture wrote. This is the test
    that goes red when a derivation input moves without a re-baseline.
    """
    assert sorted(adapter.verify(ROOT, adapter.DEFAULT_INVENTORY, adapter.SPECS)) == sorted(
        adapter.SPECS
    )


def test_registered_derivation_paths_exclude_mutable_quality_ledgers(adapter):
    """Derivation paths must name generator machinery, never mutable quality/*.json ledgers.

    Derivation paths name the machinery that produces an artifact, not the data
    a scan happens to read: drift of a data ledger under quality/ (edited by
    feature/cleanup PRs, e.g. retiring a direct-effect call site) is owned by
    that ledger's own ratchet, while drift of the generator itself -- which no
    other gate watches -- is owned by the stale-baseline gate.
    """
    offending = [
        (artifact, path)
        for artifact, spec in adapter.SPECS.items()
        for path in spec.derivation_paths
        if path.startswith("quality/") and path.endswith(".json")
    ]
    assert offending == [], (
        f"mutable quality ledgers must not appear in derivation_paths: {offending}"
    )


@pytest.mark.timeout(120)
def test_cli_verify_mode_is_green_on_the_production_tree():
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--mode", "verify"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert "verified:" in result.stdout


def test_cli_refuses_an_unknown_artifact(tmp_path):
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


def committed_row(repo: Path, *, sha: str | None = None) -> dict:
    """A well-formed row over the repo's committed artifact and source."""
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "initial capture inputs")
    return {
        "artifact": "oracle.json",
        "derivation_paths": ["src/input.py"],
        "inputs_sha256": inputs_digest_of(repo, ["src/input.py"]),
        "sha256": sha or hashlib.sha256((repo / "oracle.json").read_bytes()).hexdigest(),
    }


def test_gate_git_failure_is_refused(repo, gate):
    with pytest.raises(gate.BaselineError, match="git cat-file"):
        gate.git(repo, "cat-file", "-e", "deadbeef".ljust(40, "0") + "^{commit}")


@pytest.mark.parametrize(
    "value", ["", 5, "back\\slash", "/absolute", "../up", ".", "a//b", "trail/"]
)
def test_gate_relative_path_rejects_malformed_values(gate, value):
    with pytest.raises(gate.BaselineError, match="invalid repository path"):
        gate.relative_path(value)


def test_gate_check_artifact_rejects_malformed_rows(repo, gate):
    row = committed_row(repo)
    gate.check_artifact(repo, row)
    without_inputs = {key: value for key, value in row.items() if key != "inputs_sha256"}
    for malformed in (
        {**row, "extra": 1},
        {**row, "derived_from_commit": git(repo, "rev-parse", "HEAD")},
        without_inputs,
        [row],
    ):
        with pytest.raises(gate.BaselineError, match="must name exactly artifact"):
            gate.check_artifact(repo, malformed)
    for bad_digest in ("HEAD", "0" * 63, row["inputs_sha256"].upper()):
        with pytest.raises(gate.BaselineError, match="inputs_sha256 must be a full lowercase"):
            gate.check_artifact(repo, {**row, "inputs_sha256": bad_digest})
    with pytest.raises(gate.BaselineError, match="sha256 must be a full lowercase digest"):
        gate.check_artifact(repo, {**row, "sha256": row["sha256"].upper()})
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


def test_gate_check_inventory_rejects_malformed_documents(repo, gate):
    row = committed_row(repo)
    inventory = repo / "inventory.json"
    bad_documents = [
        {"schema_version": "2", "artifacts": [row]},
        {"schema_version": True, "artifacts": [row]},
        {"schema_version": 3, "artifacts": [row]},
        {"schema_version": 2},
        {"schema_version": 2, "artifacts": []},
        {"schema_version": 2, "artifacts": row},
        {"schema_version": 2, "artifacts": [row], "extra": True},
        [row],
    ]
    for document in bad_documents:
        inventory.write_text(json.dumps(document))
        with pytest.raises(gate.BaselineError, match="exactly schema_version 2 and a nonempty"):
            gate.check_inventory(repo, inventory)
    inventory.write_text(json.dumps({"schema_version": 1, "artifacts": [row]}))
    with pytest.raises(gate.BaselineError, match=r"schema_version 1.*--mode capture"):
        gate.check_inventory(repo, inventory)
    inventory.write_text(json.dumps({"schema_version": 2, "artifacts": [row, row]}))
    with pytest.raises(gate.BaselineError, match="duplicate artifact"):
        gate.check_inventory(repo, inventory)
    inventory.write_text(json.dumps({"schema_version": 2, "artifacts": [row]}))
    assert gate.check_inventory(repo, inventory) == 1


def test_gate_main_reports_success_and_failure(repo, gate, monkeypatch, capsys):
    row = committed_row(repo)
    inventory = repo / "inventory.json"
    inventory.write_text(json.dumps({"schema_version": 2, "artifacts": [row]}))
    monkeypatch.setattr(
        sys,
        "argv",
        ["check-stale-baselines.py", "--root", str(repo), "--inventory", str(inventory)],
    )
    assert gate.main() == 0
    assert "1 artifact(s)" in capsys.readouterr().out
    (repo / "src/input.py").write_text("version = 2\n")  # unstaged drift
    assert gate.main() == 1
    assert "oracle.json: derivation inputs changed since the capture" in capsys.readouterr().err


# --- in-process coverage of the adapter's derivation comparators ---
# The real walk and scan refuse synthetic roots by design (fail-closed source
# validation), so the comparison and rewrite logic is exercised against
# controlled derivations; the real wiring is covered by the production-tree
# tests above and the CI step.


def test_adapter_load_refuses_a_module_that_raises(tmp_path, adapter):
    broken = tmp_path / "broken.py"
    broken.write_text("raise RuntimeError('broken on purpose')\n")
    # The module's own failure propagates (after its cache entry is dropped);
    # CaptureError is reserved for refusals this tool itself decides.
    with pytest.raises(RuntimeError, match="broken on purpose"):
        adapter._load(broken, "_broken_capture_module")


def test_adapter_git_failure_is_refused(tmp_path, adapter):
    (tmp_path / "oracle.json").write_text("{}\n")  # present, but not in a repository
    spec = adapter.ArtifactSpec(
        artifact="oracle.json", derivation_paths=("src",), verify_content=lambda root: None
    )
    with pytest.raises(adapter.CaptureError, match=re.escape("oracle.json: git ls-files")):
        adapter.capture(tmp_path, tmp_path / "inventory.json", {"oracle.json": spec})


def manifest_root(tmp_path: Path, fixtures: list[dict]) -> Path:
    root = tmp_path / "golden"
    (root / "tests" / "golden_baselines").mkdir(parents=True)
    (root / "tests" / "golden_baselines" / "manifest.json").write_text(
        json.dumps({"fixtures": fixtures})
    )
    return root


def test_adapter_golden_manifest_refuses_malformed_and_moved_fixtures(tmp_path, adapter):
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


def _patch_walk(monkeypatch, unreachable: list[str], total: int) -> None:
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


def test_adapter_reachability_verify_refuses_set_and_count_drift(tmp_path, adapter, monkeypatch):
    root = baseline_root(tmp_path, ["maistro.committed"], "5 production modules")
    _patch_walk(monkeypatch, ["maistro.walk"], 5)
    failure = adapter._verify_reachability_baseline(root)
    assert "unreachable set is not the walk output" in failure
    _patch_walk(monkeypatch, ["maistro.committed"], 6)
    failure = adapter._verify_reachability_baseline(root)
    assert "_generated_from" in failure
    _patch_walk(monkeypatch, ["maistro.committed"], 5)
    assert adapter._verify_reachability_baseline(root) is None


def test_adapter_reachability_capture_rewrites_the_generated_half(tmp_path, adapter, monkeypatch):
    root = baseline_root(tmp_path, ["maistro.committed"], "5 production modules")
    _patch_walk(monkeypatch, ["maistro.walk"], 6)
    adapter._capture_reachability_baseline(root)
    document = json.loads((root / "quality" / "reachability-baseline.json").read_text())
    assert document["unreachable"] == ["maistro.walk"]
    assert document["_generated_from"] == "6 production modules"
    assert document["_comment"] == "reviewed text"  # editorial content preserved


def test_adapter_capture_leaves_bytes_untouched_when_the_derivation_matches(
    tmp_path, adapter, monkeypatch
):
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


def _patch_egress_load(monkeypatch, found: set[str]) -> None:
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


def test_adapter_egress_verify_refuses_drift_and_capture_rewrites(tmp_path, adapter, monkeypatch):
    root = egress_root(tmp_path, ["maistro.committed"])
    _patch_egress_load(monkeypatch, {"maistro.scan"})
    failure = adapter._verify_model_egress(root)
    assert "modules list is not the scan output" in failure
    adapter._capture_model_egress(root)
    document = json.loads((root / "quality" / "model-egress.json").read_text())
    assert document["modules"] == ["maistro.scan"]
    assert document["metric_definition_version"] == 2  # editorial content preserved
    assert adapter._verify_model_egress(root) is None


def test_adapter_capture_refuses_inputs_with_no_tracked_file(repo, adapter):
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "oracle.json")
    spec = adapter.ArtifactSpec(
        artifact="oracle.json",
        derivation_paths=("src/input.py", "never/other.py"),
        verify_content=lambda root: None,
    )
    with pytest.raises(
        adapter.CaptureError, match=re.escape("'never/other.py' matches no tracked file")
    ):
        adapter.capture(repo, repo / "inventory.json", {"oracle.json": spec})
    assert not (repo / "inventory.json").exists()


def test_adapter_capture_refuses_a_missing_artifact(repo, adapter):
    spec = adapter.ArtifactSpec(
        artifact="ghost.json",
        derivation_paths=("src/input.py",),
        verify_content=lambda root: None,
    )
    with pytest.raises(adapter.CaptureError, match="artifact missing"):
        adapter.capture(repo, repo / "inventory.json", {"ghost.json": spec})


def test_adapter_capture_refuses_a_malformed_inventory(repo, adapter):
    write_artifact(repo, derived_bytes(repo))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "capture")
    malformed = repo / "inventory.json"
    malformed.write_text(json.dumps({"schema_version": 2, "artifacts": [], "surprise": True}))
    with pytest.raises(adapter.CaptureError, match="not a stale-baseline inventory document"):
        adapter.capture(repo, malformed, {"oracle.json": ledger_spec(adapter)})


def test_verify_refuses_bytes_that_are_not_the_output_even_with_a_consistent_digest(repo, adapter):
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


def test_adapter_main_capture_and_error_paths(repo, adapter, monkeypatch, capsys):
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
