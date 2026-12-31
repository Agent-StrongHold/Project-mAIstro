#!/usr/bin/env python3
"""Fail when a shipped product surface has no API, UI, or CLI/TUI proof.

The ledger names each shipped surface and the test files that exercise it.
An unshipped surface is recorded as absent. It is not treated as proven.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_INIT = REPO_ROOT / "packages" / "maistro-core" / "src" / "maistro" / "cli" / "__init__.py"
SERVER_ROOT = REPO_ROOT / "packages" / "maistro-server" / "src" / "maistro_server"
SERVER_TESTS = REPO_ROOT / "packages" / "maistro-server" / "tests"
CORE_TESTS = REPO_ROOT / "packages" / "maistro-core" / "tests"
WORKSHOP = REPO_ROOT / "packages" / "maistro-workshop"
CANVAS_UI = REPO_ROOT / "packages" / "maistro-canvas" / "frontend"
ROUTE_RE = re.compile(
    r"""@(?:router|app)\.(?:get|post|put|patch|delete|websocket)\(\s*["']([^"']+)["']"""
)
INCLUDE_RE = re.compile(r"include_router\((\w+)\.router")
PREFIX_RE = re.compile(r'prefix\s*=\s*["\']([^"\']+)["\']')


def unproven(ledger: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for surface in ledger.get("surfaces", []):
        if not surface.get("shipped"):
            continue
        if not surface.get("evidence"):
            problems.append(f"{surface['id']} has no API, UI, or CLI proof")
    return problems


def _test_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [path for path in root.rglob("test*.py") if path.is_file()]


def _join_paths(*parts: str) -> str:
    path = ""
    for part in parts:
        if not part:
            continue
        if not part.startswith("/"):
            part = "/" + part
        path = path.rstrip("/") + part
    return path or "/"


def _api_router_prefix(text: str) -> str:
    marker = "router = APIRouter("
    start = text.find(marker)
    if start < 0:
        return ""
    depth = 1
    index = start + len(marker)
    while index < len(text) and depth:
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        index += 1
    args = text[start + len(marker) : index - 1]
    match = PREFIX_RE.search(args)
    return match.group(1) if match else ""


def _route_pattern(route: str) -> re.Pattern[str]:
    parts = []
    for segment in route.split("/"):
        if segment.startswith("{") and segment.endswith("}"):
            parts.append(r"[^/\s]+")
        else:
            parts.append(re.escape(segment))
    return re.compile("/".join(parts))


def _static_segments(route: str) -> list[str]:
    return [
        segment
        for segment in route.split("/")
        if segment and not (segment.startswith("{") and segment.endswith("}"))
    ]


def _evidence_for(needle: str, roots: list[Path]) -> list[str]:
    hits: list[str] = []
    route_pattern = _route_pattern(needle) if needle.startswith("/") else None
    v1_pattern = None
    if needle.startswith("/") and not needle.startswith("/v1") and not needle.startswith("/v2"):
        v1_pattern = _route_pattern("/v1" + needle)
    statics = _static_segments(needle) if needle.startswith("/") else []
    for root in roots:
        for path in _test_files(root):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            matched = needle in text
            if route_pattern is not None and route_pattern.search(text):
                matched = True
            if v1_pattern is not None and v1_pattern.search(text):
                matched = True
            if statics and all(f"/{segment}" in text for segment in statics):
                matched = True
            if matched:
                hits.append(str(path.relative_to(REPO_ROOT)))
    return sorted(set(hits))


def _cli_commands() -> list[str]:
    text = CLI_INIT.read_text(encoding="utf-8")
    return re.findall(r'add_typer\([^,]+,\s*name="([^"]+)"\)', text)


def _server_routes() -> list[str]:
    files = [path for path in SERVER_ROOT.rglob("*.py") if path.is_file()]
    prefixes: dict[str, str] = {}
    parents: dict[str, str] = {}
    file_routes: dict[str, list[str]] = {}
    stems = {path.stem for path in files}
    for path in files:
        text = path.read_text(encoding="utf-8")
        prefixes[path.stem] = _api_router_prefix(text)
        file_routes[path.stem] = ROUTE_RE.findall(text)
        for child in INCLUDE_RE.findall(text):
            if child in stems and child != path.stem:
                parents[child] = path.stem

    def composed_prefix(stem: str, seen: frozenset[str] | None = None) -> str:
        seen = seen or frozenset()
        own = prefixes.get(stem, "")
        parent = parents.get(stem)
        if parent is None or stem in seen:
            return own
        return _join_paths(composed_prefix(parent, seen | {stem}), own)

    routes: set[str] = set()
    for stem, items in file_routes.items():
        prefix = composed_prefix(stem)
        for item in items:
            routes.add(_join_paths(prefix, item))
    return sorted(routes)


def build_ledger(root: Path) -> dict[str, Any]:
    surfaces: list[dict[str, Any]] = []
    for command in _cli_commands():
        surfaces.append(
            {
                "id": f"cli.{command}",
                "kind": "cli",
                "shipped": True,
                "evidence": _evidence_for(command, [CORE_TESTS, root / "tests"]),
            }
        )
    surfaces.append(
        {
            "id": "tui.builders",
            "kind": "tui",
            "shipped": (root / "packages/maistro-core/src/maistro/cli/_builders_tui.py").is_file(),
            "evidence": _evidence_for("builders", [CORE_TESTS]),
        }
    )
    surfaces.append(
        {
            "id": "tui.launch",
            "kind": "tui",
            "shipped": (root / "packages/maistro-core/src/maistro/cli/_launch.py").is_file(),
            "evidence": _evidence_for("launch tui", [CORE_TESTS])
            or _evidence_for("launch", [CORE_TESTS]),
        }
    )
    for route in _server_routes():
        surfaces.append(
            {
                "id": f"api.server:{route}",
                "kind": "api",
                "shipped": True,
                "evidence": _evidence_for(route, [SERVER_TESTS]),
            }
        )
    surfaces.append(
        {
            "id": "ui.workshop",
            "kind": "ui",
            "shipped": (root / "packages/maistro-workshop").is_dir(),
            "evidence": [],
        }
    )
    canvas_tests = list(CANVAS_UI.rglob("*.test.*")) if CANVAS_UI.is_dir() else []
    surfaces.append(
        {
            "id": "ui.canvas",
            "kind": "ui",
            "shipped": CANVAS_UI.is_dir(),
            "evidence": [str(path.relative_to(REPO_ROOT)) for path in canvas_tests[:20]],
        }
    )
    return {"schema": 1, "surfaces": surfaces}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    ledger = build_ledger(REPO_ROOT)
    if args.output:
        args.output.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    problems = unproven(ledger)
    if problems:
        print("product surface proof failed:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"product surface proof held: {len(ledger['surfaces'])} surfaces")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
