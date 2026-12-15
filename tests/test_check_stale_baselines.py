"""Exercise the drift primitive through its public CLI in a real tiny Git repo."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check-stale-baselines.py"


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def capture(tmp_path: Path):
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    git(tmp_path, "config", "user.name", "Stale baseline test")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/product.py").write_text("version = 1\n")
    (tmp_path / "oracle.json").write_text('{"version": 1}\n')
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "initial capture inputs")
    row = {
        "artifact": "oracle.json",
        "derived_from_commit": git(tmp_path, "rev-parse", "HEAD"),
        "derivation_paths": ["src"],
        "sha256": hashlib.sha256((tmp_path / "oracle.json").read_bytes()).hexdigest(),
    }
    return tmp_path, row


def check(root: Path, row: dict) -> subprocess.CompletedProcess:
    inventory = root / "inventory.json"
    inventory.write_text(json.dumps({"schema_version": 1, "artifacts": [row]}))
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


@pytest.mark.parametrize("state", ["unstaged", "staged", "committed", "deleted", "new", "ignored"])
def test_source_drift_fails(capture, state):
    root, row = capture
    source = root / "src/product.py"
    if state == "deleted":
        source.unlink()
    elif state in {"new", "ignored"}:
        (root / "src/new.py").write_text("new capture input\n")
        if state == "ignored":
            (root / ".gitignore").write_text("src/new.py\n")
    else:
        source.write_text("version = 2\n")
        if state in {"staged", "committed"}:
            git(root, "add", "src")
        if state == "committed":
            git(root, "commit", "-qm", "product moved")
    result = check(root, row)
    assert result.returncode == 1
    assert "stale since" in result.stderr


def test_rerendered_fixture_passes_drift_check(capture):
    root, row = capture
    (root / "src/product.py").write_text("version = 2\n")
    git(root, "add", "src")
    git(root, "commit", "-qm", "product moved")
    assert check(root, row).returncode == 1
    # A tiny deterministic capture, not a claim about production capture tooling.
    version = (root / "src/product.py").read_text().split(" = ")[1].strip()
    (root / "oracle.json").write_text(json.dumps({"version": int(version)}))
    row["derived_from_commit"] = git(root, "rev-parse", "HEAD")
    row["sha256"] = hashlib.sha256((root / "oracle.json").read_bytes()).hexdigest()
    assert check(root, row).returncode == 0


def test_artifact_edit_fails(capture):
    root, row = capture
    (root / "oracle.json").write_text("fabricated")
    result = check(root, row)
    assert result.returncode == 1
    assert "digest mismatch" in result.stderr


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("derived_from_commit", "0" * 40, "git cat-file"),
        ("derived_from_commit", "HEAD", "full commit SHA"),
        ("derivation_paths", [], "nonempty"),
        ("derivation_paths", ["absent"], "git cat-file"),
        ("derivation_paths", ["../outside"], "invalid repository path"),
        ("derivation_paths", [":(glob)**"], "git cat-file"),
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


def test_empty_inventory_fails(tmp_path):
    inventory = tmp_path / "empty.json"
    inventory.write_text('{"schema_version": 1, "artifacts": []}')
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--inventory", str(inventory)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "nonempty artifacts" in result.stderr
