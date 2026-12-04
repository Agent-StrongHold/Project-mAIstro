#!/usr/bin/env python3
"""The engine is maistro-server: the old name cannot come back unmarked (#2672).

The engine was renamed `maistro-engine` → `maistro-server` in #2672 (legacy-name: maistro-engine). Before that change the old
name appeared 3,321 times across docs, tests, packages, CI, and the deploy
surface — every install path, quickstart, and deploy template published a
product name the shipped module did not carry (`python -m maistro_server`
was already the entrypoint). This gate holds the tree to the rename:

- every tracked file is scanned for the old token in its written forms
  (`maistro-engine`, `MAISTRO_ENGINE`, `maistro_engine`, `Maistro Engine`,  # legacy-name: maistro-engine
  case-insensitively, separator-insensitive), in content and in file names;
- an occurrence that merely names the old name as history — a migration
  note, a compat path for pre-rename installs — passes only when the same
  line carries the `legacy-name:` marker, so a reader can grep every
  deliberate occurrence in one command and anything else fails loudly.

Exclusions are read-only records the rename must not falsify:

- `REPAIR-NOTES-*` / `75-repair-notes.md` — historical repair-round records;
  they describe what shipped under the old name at the time.
- `packages/maistro-evolve/src/maistro_evolve/benchmarks/` — the repo-history
  corpus embeds real historical diffs and the vendored third-party IFEval
  tree ships upstream notices; both are provenance-pinned (the benchmark
  provenance gate) and are evidence, not live naming.
- `scripts/vendor_ifeval.py` — embeds the same upstream notice text the
  vendored tree carries; editing it would desync the vendoring contract.

Run: `python3 scripts/check-naming-server.py`
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Any written form of the old name: separators -, _, ., or a space, and any
# letter case. `maistro-engine-research`, `MAISTRO_ENGINE_IMAGE`, and  # legacy-name: maistro-engine
# `find_maistro_engine_root` all match through the shared prefix.  # legacy-name: maistro-engine
OLD_NAME = re.compile(r"maistro[-_. ]?engine", re.IGNORECASE)

# A line that names the old name on purpose — a migration note, a compat
# path, a "this used to be called" record — marks itself so the gate can
# tell deliberate history from reintroduction.
MARKER = re.compile(r"legacy-name:", re.IGNORECASE)

# Read-only historical records excluded from the scan, as git-path prefixes
# (a trailing "/" marks a directory). Each entry states why it is excluded;
# the exclusion list is the honest part of the gate — an unstated skip would
# be a hole dressed up as scope.
EXCLUDED_PREFIXES: tuple[tuple[str, str], ...] = (
    ("REPAIR-NOTES-", "historical repair-round record; describes what shipped under the old name"),
    (
        "75-repair-notes.md",
        "historical repair-round record; describes what shipped under the old name",
    ),
    (
        "packages/maistro-evolve/src/maistro_evolve/benchmarks/",
        "provenance-pinned corpus (real historical diffs) and vendored third-party IFEval content",
    ),
    (
        "scripts/vendor_ifeval.py",
        "embeds the vendored upstream notice verbatim; editing it would desync the vendoring contract",
    ),
)

# Paths are read as bytes and decoded permissively: a lockfile or fixture with
# an odd byte must not crash the gate into silence.
_DECODE_ERRORS = "replace"


def tracked_files() -> list[str]:
    """Every git-tracked path, repo-relative.

    `git ls-files` rather than `Path.rglob`: it respects ignore rules (no
    `.venv`, no `node_modules`, no build output) and it is the same universe
    CI checks out.
    """
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    return sorted(p for p in out.stdout.decode("utf-8", errors=_DECODE_ERRORS).split("\0") if p)


def excluded(path: str) -> str | None:
    """The exclusion reason for a path, or None when it is scanned."""
    for prefix, reason in EXCLUDED_PREFIXES:
        if path == prefix or path.startswith(prefix):
            return reason
    return None


def scan_text(text: str) -> list[int]:
    """Line numbers (1-based) carrying an unmarked old-name occurrence."""
    hits: list[int] = []
    for no, line in enumerate(text.splitlines(), start=1):
        if OLD_NAME.search(line) and not MARKER.search(line):
            hits.append(no)
    return hits


def check() -> list[str]:
    """Every violation: renamed paths first, then unmarked content hits."""
    failures: list[str] = []
    for path in tracked_files():
        reason = excluded(path)
        if reason is not None:
            continue
        if OLD_NAME.search(Path(path).name):
            failures.append(f"{path}: file NAME carries the old name; rename the file (#2672)")
        try:
            text = (ROOT / path).read_text(encoding="utf-8", errors=_DECODE_ERRORS)
        except OSError as exc:
            failures.append(f"{path}: unreadable ({exc})")
            continue
        for no in scan_text(text):
            failures.append(f"{path}:{no}: old engine name without a `legacy-name:` marker (#2672)")
    return failures


def main() -> int:
    failures = check()
    if failures:
        print(f"FAIL: {len(failures)} old-name occurrence(s) without a `legacy-name:` marker:\n")
        for failure in failures:
            print(f"  {failure}")
        print(
            "\nThe engine is maistro-server (#2672). Rename the occurrence, or mark it "
            "`legacy-name:` on the same line when it deliberately names history "
            "(a migration note, a compat path for pre-rename installs)."
        )
        return 1
    print("OK: no unmarked old-engine-name occurrences in tracked files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
