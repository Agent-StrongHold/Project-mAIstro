#!/usr/bin/env python3
"""The frontend ships no bee/hive branding — checked escape-aware (#2671).

During staging UAT the owner retired the bee theme: "we went full orchestra
theme"; all bee theming and naming are gone. The direction was made but never
dispatched, so `packages/core.shell` kept shipping it on every
branch and worktree. This gate is the enforcement half of the cutover (AC-1).

Why the gate must be escape-aware
---------------------------------
Of the source lines that carried the bee emoji when this gate was written,
only a minority stored it literally. The rest stored it as the JavaScript
surrogate escape `\\uD83D\\uDC1D` — invisible to a plain emoji grep, which
reports 2 matches and passes a tree that still has the emoji on 6 more lines.
The e2e suite mixed both forms too. So this gate matches every textual form
the emoji can take in the trees it scans:

- the literal character (U+1F41D)
- the JS/JSON surrogate pair `\\uD83D\\uDC1D` (and its reversed order)
- the codepoint escapes `\\u{1F41D}` / `\\U0001F41D`
- the HTML entities `&#128029;` / `&#x1f41d;`

...plus the retired brand vocabulary as words: hive, bee, swarm, honeycomb,
and the exact strings "Hive Conductor" / "Welcome to Hive".

What is allowed, explicitly
---------------------------
The issue separates user-facing branding (AC-1: gone) from non-UI
identifiers (AC-4: renamed or explicitly recorded out of scope). Renaming
`hive_*` localStorage keys would silently reset every returning user's UI
state; `core-host` is the package/container slug; `hive.rum.v1` is a
committed wire contract; `hive:8101` is the e2e compose hostname. Those
identifier forms are allowlisted here by shape (not by file), and their
out-of-scope record lives in `docs/specs/SPEC-287-orchestra-theming-cutover.md`.
Adding a new identifier form to the allowlist is a decision — do it in that
spec, not silently here.

`src/api/types.gen.ts` is excluded as a generated artifact (regenerated from
the backend's OpenAPI document in CI, which diffs it), but the backend
docstrings it mirrors are the backend tree's to keep honest.

Run: python3 scripts/check-frontend-no-bee-theme.py [--root PATH]
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = REPO_ROOT / "packages" / "core.shell"

#: Directories never scanned (build output, dependencies, reports).
SKIP_DIRS = frozenset(
    {"node_modules", "dist", "coverage", "playwright-report", "test-results", ".git"}
)

#: Generated artifacts excluded from the word/emoji scan; both are produced
#: by `dump-hive-openapi.py` + `gen:api` from the backend's OpenAPI document
#: (CI regenerates and diffs types.gen.ts, and openapi.json is gitignored),
#: so a branding regression there is caught at its source — the backend
#: docstring — not echoed here.
EXCLUDED_FILES = frozenset(
    {
        Path("src") / "api" / "types.gen.ts",
        Path("openapi.json"),
    }
)

SCANNED_SUFFIXES = frozenset(
    {".ts", ".tsx", ".js", ".mjs", ".html", ".css", ".json", ".md", ".svg"}
)

#: Every textual form the bee emoji (U+1F41D) can take in source. The
#: surrogate pair is what a plain emoji grep misses — the reason this gate
#: exists (#2671 method note).
EMOJI_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile("\U0001f41d"),
    re.compile(r"\\uD83D\\uDC1D", re.IGNORECASE),
    re.compile(r"\\uDC1D\\uD83D", re.IGNORECASE),
    re.compile(r"\\u\{1F41D\}", re.IGNORECASE),
    re.compile(r"\\U0001F41D", re.IGNORECASE),
    re.compile(r"&#128029;"),
    re.compile(r"&#x1F41D;", re.IGNORECASE),
)

#: Retired brand vocabulary, matched as words so identifiers never trip it.
WORD_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bhives?\b", re.IGNORECASE),
    re.compile(r"\bbees?\b", re.IGNORECASE),
    re.compile(r"\bswarms?\b", re.IGNORECASE),
    re.compile(r"\bhoneycomb\b", re.IGNORECASE),
    re.compile(r"Hive Conductor"),
    re.compile(r"Welcome to Hive"),
)

#: Identifier forms the issue records out of scope (AC-4), stripped per line
#: before word matching. Shape-based, not file-based: a new use of these
#: forms is allowed anywhere, which is exactly why the list is short and the
#: spec owns the decision to extend it.
ALLOWED_IDENTIFIERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"core-host[\w-]*", re.IGNORECASE),  # package/container/workflow slugs
    # The cutover renamed the package but kept the CI check/job names
    # (hive-conductor-e2e, -e2e-ui, -compose-durability, ...) stable against
    # the live GitHub ruleset, so those slug-shaped identifiers still appear
    # in tree text (comments, spec fixtures) and must stay stripped here.
    re.compile(r"hive-conductor[\w-]*", re.IGNORECASE),  # legacy CI check/job slugs
    re.compile(r"hive_[A-Za-z0-9_]+"),  # localStorage keys (hive_onboarded, ...)
    re.compile(r"HIVE_[A-Z0-9_]+"),  # environment variables
    re.compile(r"hive\.rum\.v1"),  # RUM wire contract
    re.compile(r"hive:"),  # e2e compose hostname (http://hive:8101, [hive:...)
)


def _strip_allowed(line: str) -> str:
    for pattern in ALLOWED_IDENTIFIERS:
        line = pattern.sub("", line)
    return line


def _scan_file(rel: Path, text: str) -> list[str]:
    """Return findings for one file's text."""
    findings: list[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if any(pattern.search(line) for pattern in EMOJI_PATTERNS):
            findings.append(f"{rel}:{lineno}: bee emoji in escaped/literal form")
            continue
        stripped = _strip_allowed(line)
        for pattern in WORD_PATTERNS:
            match = pattern.search(stripped)
            if match:
                findings.append(f"{rel}:{lineno}: retired branding word {match.group(0)!r}")
                break
    return findings


def find_violations(root: Path) -> list[str]:
    """Return `file:line: matched-text` findings under `root`, sorted."""
    findings: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix.lower() not in SCANNED_SUFFIXES:
            continue
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if rel in EXCLUDED_FILES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            findings.append(f"{rel}: not decodable as UTF-8")
            continue
        findings.extend(_scan_file(rel, text))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="frontend tree to scan")
    args = parser.parse_args(argv)
    root = args.root.resolve()

    findings = find_violations(root)
    if findings:
        print(f"FAIL: {len(findings)} bee/hive branding site(s) under {root}:\n")
        for finding in findings:
            print(f"  {finding}")
        print(
            "\nUser-facing bee/hive branding is retired (#2671). Replace the copy "
            "with the ratified orchestra vocabulary\n(docs/specs/SPEC-287-orchestra-theming-cutover.md); "
            "identifier forms above are allowlisted by shape —\nif this finding is an identifier, "
            "record it in the spec before allowlisting it here."
        )
        return 1
    print(f"OK: no bee/hive branding under {root} (emoji matched in all escape forms)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
