"""Exercise the drift primitive through its public CLI in a real tiny Git repo."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check-stale-baselines.py"
DRIFTED = "derivation inputs changed since the capture"


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def expected_inputs_digest(root: Path, files: list[str]) -> str:
    """The documented inputs digest, written out independently of the gate."""
    digest = hashlib.sha256()
    for name in sorted(files, key=lambda path: path.encode("utf-8")):
        content = hashlib.sha256((root / name).read_bytes()).hexdigest()
        digest.update(name.encode("utf-8") + b"\0" + content.encode("ascii") + b"\n")
    return digest.hexdigest()


@pytest.fixture
def capture(tmp_path: Path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "user.name", "Stale baseline test")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/product.py").write_text("version = 1\n")
    (tmp_path / "src/helper.py").write_text("helper = 1\n")
    (tmp_path / "oracle.json").write_text('{"version": 1}\n')
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial capture inputs")
    row = {
        "artifact": "oracle.json",
        "derivation_paths": ["src"],
        "inputs_sha256": expected_inputs_digest(tmp_path, ["src/helper.py", "src/product.py"]),
        "sha256": hashlib.sha256((tmp_path / "oracle.json").read_bytes()).hexdigest(),
    }
    return tmp_path, row


def check(root: Path, row: dict, schema_version: object = 2) -> subprocess.CompletedProcess:
    inventory = root / "inventory.json"
    inventory.write_text(json.dumps({"schema_version": schema_version, "artifacts": [row]}))
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--inventory", str(inventory)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_unchanged_and_unrelated_changes_pass(capture):
    root, row = capture
    (root / "unrelated.txt").write_text("not a capture input")
    git(root, "add", "unrelated.txt")
    git(root, "commit", "-qm", "unrelated change")
    result = check(root, row)
    assert result.returncode == 0, result.stderr
    assert "1 artifact(s)" in result.stdout


def _drift(root: Path, state: str) -> None:
    """Move the derivation inputs under `src` in one of the ways a PR can."""
    source = root / "src/product.py"
    if state in {"unstaged", "staged", "committed"}:
        source.write_text("version = 2\n")
        if state != "unstaged":
            git(root, "add", "src")
        if state == "committed":
            git(root, "commit", "-qm", "product moved")
    elif state == "deleted":
        source.unlink()
    elif state == "git-rm":
        git(root, "rm", "-q", "src/helper.py")
    elif state == "renamed":
        # Same sort position, so only the path itself can tell the trees apart.
        git(root, "mv", "src/helper.py", "src/helper_renamed.py")
    else:
        (root / "src/new.py").write_text("new capture input\n")
        if state == "new-tracked":
            git(root, "add", "src/new.py")
        if state == "ignored":
            (root / ".gitignore").write_text("src/new.py\n")


@pytest.mark.parametrize(
    ("state", "error"),
    [
        ("unstaged", DRIFTED),
        ("staged", DRIFTED),
        ("committed", DRIFTED),
        ("deleted", "missing, a symlink, or not a regular file"),
        ("git-rm", DRIFTED),
        ("renamed", DRIFTED),
        ("new-tracked", DRIFTED),
        ("untracked", "untracked files under derivation paths: src/new.py"),
        ("ignored", "untracked files under derivation paths: src/new.py"),
    ],
)
def test_source_drift_fails(capture, state, error):
    root, row = capture
    _drift(root, state)
    result = check(root, row)
    assert result.returncode == 1
    assert error in result.stderr


def test_restored_inputs_and_mode_only_changes_pass(capture):
    root, row = capture
    (root / "src/product.py").write_text("version = 2\n")
    git(root, "commit", "-qam", "product moved")
    assert DRIFTED in check(root, row).stderr
    (root / "src/product.py").write_text("version = 1\n")
    git(root, "commit", "-qam", "product restored")
    (root / "src/helper.py").chmod(0o755)
    git(root, "commit", "-qam", "mode only")
    assert git(root, "ls-files", "-s", "src/helper.py").startswith("100755")
    result = check(root, row)
    assert result.returncode == 0, result.stderr


def test_rerendered_fixture_passes_drift_check(capture):
    root, row = capture
    (root / "src/product.py").write_text("version = 2\n")
    git(root, "add", "src")
    git(root, "commit", "-qm", "product moved")
    assert check(root, row).returncode == 1
    # A tiny deterministic capture, not a claim about production capture tooling.
    version = (root / "src/product.py").read_text().split(" = ")[1].strip()
    (root / "oracle.json").write_text(json.dumps({"version": int(version)}))
    row["inputs_sha256"] = expected_inputs_digest(root, ["src/helper.py", "src/product.py"])
    row["sha256"] = hashlib.sha256((root / "oracle.json").read_bytes()).hexdigest()
    assert check(root, row).returncode == 0


def test_artifact_edit_fails(capture):
    root, row = capture
    (root / "oracle.json").write_text("fabricated")
    result = check(root, row)
    assert result.returncode == 1
    assert "digest mismatch" in result.stderr


def test_tracked_symlink_under_an_input_path_is_refused(capture):
    root, row = capture
    (root / "src/link.py").symlink_to("product.py")
    git(root, "add", "src/link.py")
    git(root, "commit", "-qm", "symlinked input")
    result = check(root, row)
    assert result.returncode == 1
    assert "src/link.py is missing, a symlink, or not a regular file" in result.stderr


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("inputs_sha256", "0" * 64, DRIFTED),
        ("inputs_sha256", "HEAD", "inputs_sha256 must be a full lowercase digest"),
        ("derivation_paths", [], "nonempty"),
        ("derivation_paths", ["absent"], "'absent' matches no tracked file"),
        ("derivation_paths", ["../outside"], "invalid repository path"),
        ("derivation_paths", [":(glob)**"], "matches no tracked file"),
        ("derivation_paths", ["src", "src"], "duplicate derivation"),
        ("artifact", "../outside.json", "invalid repository path"),
        ("sha256", "bad", "full lowercase digest"),
    ],
)
def test_invalid_provenance_fails_closed(capture, field, value, error):
    root, row = capture
    row[field] = value
    result = check(root, row)
    assert result.returncode == 1
    assert error in result.stderr


def test_schema_1_inventory_names_the_capture_command(capture):
    root, row = capture
    result = check(root, row, schema_version=1)
    assert result.returncode == 1
    assert "schema_version 1" in result.stderr
    assert "capture-baseline-provenance.py --mode capture" in result.stderr


def test_empty_inventory_fails(tmp_path):
    inventory = tmp_path / "empty.json"
    inventory.write_text('{"schema_version": 2, "artifacts": []}')
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--inventory", str(inventory)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "nonempty artifacts" in result.stderr
