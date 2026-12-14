#!/usr/bin/env python3
"""Check explicitly supplied artifact provenance for source drift (#2884).

This is the drift primitive, not capture authentication. A digest binds artifact
bytes but cannot prove who captured them. Do not wire this into required CI
until the inventory and independently replayable capture adapters are reviewed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]


class BaselineError(ValueError):
    """Invalid provenance, unresolved history, or stale reference data."""


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise BaselineError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def relative_path(value: object) -> str:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise BaselineError(f"invalid repository path: {value!r}")
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or str(path) != value or value == ".":
        raise BaselineError(f"invalid repository path: {value!r}")
    return value


def check_artifact(root: Path, row: object) -> None:
    if not isinstance(row, dict) or set(row) != {
        "artifact",
        "derived_from_commit",
        "derivation_paths",
        "sha256",
    }:
        raise BaselineError(
            "artifact must name artifact, derived_from_commit, derivation_paths, sha256"
        )
    artifact = relative_path(row["artifact"])
    commit = row["derived_from_commit"]
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise BaselineError(f"{artifact}: derived_from_commit must be a full commit SHA")
    # No guessed refs, abbreviated SHAs, or disconnected histories.
    git(root, "cat-file", "-e", f"{commit}^{{commit}}")
    git(root, "merge-base", "--is-ancestor", commit, "HEAD")
    paths = row["derivation_paths"]
    if not isinstance(paths, list) or not paths:
        raise BaselineError(f"{artifact}: derivation_paths must be nonempty")
    paths = [relative_path(path) for path in paths]
    if len(set(paths)) != len(paths):
        raise BaselineError(f"{artifact}: duplicate derivation paths")
    for path in paths:
        git(root, "cat-file", "-e", f"{commit}:{path}")
    literal_paths = [f":(literal){path}" for path in paths]
    # Compare against the working tree, not just HEAD: staged/unstaged edits
    # and deletions count too. Disable external diff/textconv configuration.
    changed = git(
        root, "diff", "--no-ext-diff", "--no-textconv", "--name-only", commit, "--", *literal_paths
    )
    # diff does not see newly created source files. Include ignored additions
    # as well; capture inputs must not silently grow behind an ignore rule.
    added = git(root, "ls-files", "--others", "--", *literal_paths)
    if changed or added:
        raise BaselineError(f"{artifact}: stale since {commit}:\n{changed}{added}".rstrip())
    file = root / artifact
    if not file.resolve().is_relative_to(root.resolve()) or not file.is_file():
        raise BaselineError(f"{artifact}: missing artifact or path escapes repository")
    digest = row["sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise BaselineError(f"{artifact}: sha256 must be a full lowercase digest")
    if hashlib.sha256(file.read_bytes()).hexdigest() != digest:
        raise BaselineError(f"{artifact}: artifact digest mismatch")


def check_inventory(root: Path, inventory: Path) -> int:
    document = json.loads(inventory.read_text(encoding="utf-8"))
    if (
        not isinstance(document, dict)
        or set(document) != {"schema_version", "artifacts"}
        or type(document["schema_version"]) is not int
        or document["schema_version"] != 1
        or not isinstance(document["artifacts"], list)
        or not document["artifacts"]
    ):
        raise BaselineError("inventory must have schema_version 1 and a nonempty artifacts list")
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
    print(f"ok: {count} artifact(s) have unchanged derivation paths and matching bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
