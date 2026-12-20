#!/usr/bin/env python3
"""Check explicitly supplied artifact provenance for source drift (#2884).

Each inventory row records a content digest of the artifact's derivation
inputs (`inputs_sha256`) and of the artifact bytes (`sha256`). This gate
recomputes both against the working tree and fails when either moved: a
derivation input changed since the recorded capture, or the artifact was
edited. Rows name no commit, so the gate needs no history and gives the same
verdict on a squash-merged commit as on the branch that captured the row.

This is the drift primitive, not capture authentication. A digest binds bytes
but cannot prove who computed it; refusing provenance a real capture would not
have written is the job of `capture-baseline-provenance.py --mode verify`,
which re-runs the derivations and reuses `inputs_digest` from this file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_VERSION = 2
ROW_KEYS = ("artifact", "derivation_paths", "inputs_sha256", "sha256")
CAPTURE_COMMAND = "uv run python scripts/capture-baseline-provenance.py --mode capture"


class BaselineError(ValueError):
    """Invalid provenance, unreadable derivation inputs, or stale reference data."""


def git(root: Path, *args: str) -> bytes:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    if result.returncode:
        stderr = result.stderr.decode("utf-8", "replace").strip()
        raise BaselineError(f"git {' '.join(args)}: {stderr}")
    return result.stdout


def relative_path(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise BaselineError(f"invalid repository path: {value!r}")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value or value == ".":
        raise BaselineError(f"invalid repository path: {value!r}")
    return value


def _names(output: bytes) -> list[bytes]:
    return [name for name in output.split(b"\0") if name]


def _tracked_inputs(root: Path, paths: Sequence[str]) -> list[bytes]:
    """Tracked files under the declared paths, each once, in byte order."""
    literal = [f":(literal){path}" for path in paths]
    # No --exclude-standard: an ignored file under a derivation path counts,
    # so capture inputs cannot silently grow behind an ignore rule.
    untracked = _names(git(root, "ls-files", "-z", "--others", "--", *literal))
    if untracked:
        listed = ", ".join(os.fsdecode(name) for name in untracked)
        raise BaselineError(f"untracked files under derivation paths: {listed}")
    files: set[bytes] = set()
    for path, pathspec in zip(paths, literal, strict=True):
        tracked = _names(git(root, "ls-files", "-z", "--cached", "--", pathspec))
        if not tracked:
            raise BaselineError(f"derivation path {path!r} matches no tracked file")
        files.update(tracked)
    return sorted(files)


def inputs_digest(root: Path, paths: Sequence[str]) -> str:
    """SHA-256 over `path NUL sha256(bytes) LF` for every input file, in path byte order.

    Computed against the working tree, so staged and unstaged edits count.
    File mode is deliberately not part of the digest.
    """
    digest = hashlib.sha256()
    for name in _tracked_inputs(root, paths):
        file = root / os.fsdecode(name)
        if file.is_symlink() or not file.is_file():
            raise BaselineError(
                f"derivation input {os.fsdecode(name)} is missing, a symlink, or not a regular file"
            )
        content = hashlib.sha256(file.read_bytes()).hexdigest().encode("ascii")
        digest.update(name + b"\0" + content + b"\n")
    return digest.hexdigest()


def is_digest(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def derivation_paths(artifact: str, value: object) -> list[str]:
    if not isinstance(value, list) or not value:
        raise BaselineError(f"{artifact}: derivation_paths must be nonempty")
    paths = [relative_path(path) for path in value]
    if len(set(paths)) != len(paths):
        raise BaselineError(f"{artifact}: duplicate derivation paths")
    return paths


def check_artifact(root: Path, row: object) -> None:
    if not isinstance(row, dict) or set(row) != set(ROW_KEYS):
        raise BaselineError(f"artifact must name exactly {', '.join(ROW_KEYS)}")
    artifact = relative_path(row["artifact"])
    paths = derivation_paths(artifact, row["derivation_paths"])
    if not is_digest(row["inputs_sha256"]):
        raise BaselineError(f"{artifact}: inputs_sha256 must be a full lowercase digest")
    if inputs_digest(root, paths) != row["inputs_sha256"]:
        raise BaselineError(
            f"{artifact}: derivation inputs changed since the capture "
            f"({', '.join(paths)}); re-run {CAPTURE_COMMAND}"
        )
    file = root / artifact
    if not file.resolve().is_relative_to(root.resolve()) or not file.is_file():
        raise BaselineError(f"{artifact}: missing artifact or path escapes repository")
    if not is_digest(row["sha256"]):
        raise BaselineError(f"{artifact}: sha256 must be a full lowercase digest")
    if hashlib.sha256(file.read_bytes()).hexdigest() != row["sha256"]:
        raise BaselineError(f"{artifact}: artifact digest mismatch")


def check_inventory(root: Path, inventory: Path) -> int:
    document = json.loads(inventory.read_text(encoding="utf-8"))
    version = document.get("schema_version") if isinstance(document, dict) else None
    if type(version) is int and version == 1:
        raise BaselineError(
            "inventory is schema_version 1, whose rows name a commit; "
            f"regenerate it with {CAPTURE_COMMAND}"
        )
    if (
        not isinstance(document, dict)
        or set(document) != {"schema_version", "artifacts"}
        or type(version) is not int
        or version != SCHEMA_VERSION
        or not isinstance(document["artifacts"], list)
        or not document["artifacts"]
    ):
        raise BaselineError(
            f"inventory must have exactly schema_version {SCHEMA_VERSION} "
            "and a nonempty artifacts list"
        )
    seen: set[str] = set()
    for row in document["artifacts"]:
        check_artifact(root, row)
        if row["artifact"] in seen:
            raise BaselineError(f"duplicate artifact: {row['artifact']}")
        seen.add(row["artifact"])
    return len(seen)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--inventory", type=Path, required=True)
    args = parser.parse_args()
    try:
        count = check_inventory(args.root, args.inventory)
    except (BaselineError, OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"ok: {count} artifact(s) have unchanged derivation inputs and matching bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
