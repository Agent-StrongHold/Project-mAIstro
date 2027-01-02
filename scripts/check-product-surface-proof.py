#!/usr/bin/env python3
"""Fail when a shipped product surface has no API, UI, or CLI/TUI proof.

The ledger names each shipped surface and the test files that exercise it.
Evidence is an actual client, CLI, or UI invocation, not incidental text. An
unshipped surface is recorded as absent. It is not treated as proven.
"""

from __future__ import annotations

import argparse
import functools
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
CANVAS_UI = REPO_ROOT / "packages" / "maistro-canvas" / "frontend"
ROUTE_RE = re.compile(
    r"""@(?:router|app)\.(get|post|put|patch|delete|websocket)\(\s*["']([^"']+)["']"""
)
INCLUDE_RE = re.compile(r"include_router\((\w+)\.router")
PREFIX_RE = re.compile(r'prefix\s*=\s*["\']([^"\']+)["\']')
HTTP_CALL_RE = re.compile(r"(?:^|[\s.])(get|post|put|patch|delete)\(\s*", re.I | re.M)
WS_CALL_RE = re.compile(r"websocket_connect\(\s*", re.I)
METHOD_PATH_CALL_RE = re.compile(
    r"""\.(?:request|call)\(\s*["'](GET|POST|PUT|PATCH|DELETE)["']\s*,\s*""",
    re.I,
)
IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
BRACE_NAME_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.]*)\}")
HELPER_PREFIX_RE = re.compile(r"""["'](/[^"']+)["']\s*\+\s*[A-Za-z_]""")
PATH_LITERAL_RE = re.compile(r"""[fF]?["'](/[^"']+)["']""")
_CLI_MODULE_OVERRIDES = {"extension": "_extension_authoring"}
_CORPUS: dict[Path, list[tuple[Path, str]]] = {}
_HTTP_ARGS: dict[tuple[Path, str], list[str]] = {}
_LEDGERS: dict[Path, dict[str, Any]] = {}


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


def _corpus(root: Path) -> list[tuple[Path, str]]:
    """Test files under one root, read once.

    The ledger asks every surface for evidence. Re-reading the same tree per
    surface made the root coverage job's 30-second cap fire on a scan that
    otherwise holds.
    """
    key = root.resolve()
    cached = _CORPUS.get(key)
    if cached is not None:
        return cached
    rows: list[tuple[Path, str]] = []
    for path in _test_files(root):
        try:
            rows.append((path, path.read_text(encoding="utf-8")))
        except OSError:
            continue
    _CORPUS[key] = rows
    return rows


def _cached_http_args(path: Path, text: str, method: str) -> list[str]:
    key = (path, method)
    cached = _HTTP_ARGS.get(key)
    if cached is None:
        cached = _http_call_args(text, method)
        _HTTP_ARGS[key] = cached
    return cached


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


@functools.cache
def _route_pattern(route: str) -> re.Pattern[str]:
    parts = []
    for segment in route.split("/"):
        if segment.startswith("{") and segment.endswith("}"):
            parts.append(r"[^/\s]+")
        else:
            parts.append(re.escape(segment))
    return re.compile("/".join(parts))


def _skip_ws(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t\n":
        index += 1
    return index


def _read_string(text: str, index: int) -> str | None:
    if index < len(text) and text[index] in "fFrR":
        index += 1
    if index >= len(text) or text[index] not in "\"'":
        return None
    quote = text[index]
    if text.startswith(quote * 3, index):
        quote = quote * 3
        index += 3
    else:
        index += 1
    start = index
    while index < len(text):
        if text.startswith(quote, index):
            return text[start:index]
        if len(quote) == 1 and text[index] == "\\":
            index += 2
            continue
        index += 1
    return None


def _assignment_value(text: str, name: str, before: int) -> str | None:
    lookup = name.rsplit(".", 1)[-1]
    pattern = re.compile(rf"^\s*{re.escape(lookup)}\s*=\s*", re.M)
    last = None
    for match in pattern.finditer(text, 0, before):
        last = match
    if last is None:
        return None
    return _read_string(text, _skip_ws(text, last.end()))


def _function_return_string(text: str, name: str) -> str | None:
    lookup = name.rsplit(".", 1)[-1]
    match = re.search(rf"def {re.escape(lookup)}\s*\(", text)
    if match is None:
        return None
    window = text[match.start() : match.start() + 800]
    ret = re.search(r"return\s+", window)
    if ret is None:
        return None
    return _read_string(window, _skip_ws(window, ret.end()))


def _name_value(text: str, name: str, before: int) -> str | None:
    return _assignment_value(text, name, before) or _function_return_string(text, name)


def _expand_arg(arg: str, text: str, before: int) -> str:
    for name in BRACE_NAME_RE.findall(arg):
        value = _name_value(text, name, before)
        if value is not None:
            arg = arg.replace("{" + name + "}", value)
    return arg


def _call_argument(text: str, paren_at: int) -> str | None:
    index = _skip_ws(text, paren_at)
    raw = _read_string(text, index)
    if raw is not None:
        return _expand_arg(raw, text, paren_at)
    ident = IDENT_RE.match(text[index:])
    if ident is None:
        return None
    assigned = _name_value(text, ident.group(), paren_at)
    if assigned is None:
        return None
    return _expand_arg(assigned, text, paren_at)


def _arg_candidates(arg: str, text: str) -> list[str]:
    candidates = [arg]
    for prefix in HELPER_PREFIX_RE.findall(text):
        suffix = arg if arg.startswith("/") else "/" + arg
        candidates.append(prefix.rstrip("/") + suffix)
    if BRACE_NAME_RE.search(arg):
        for literal in PATH_LITERAL_RE.findall(text):
            filled = arg
            for name in BRACE_NAME_RE.findall(arg):
                filled = filled.replace("{" + name + "}", literal)
            candidates.append(filled)
    return candidates


def _http_call_args(text: str, method: str) -> list[str]:
    args: list[str] = []
    if method == "WEBSOCKET":
        matches = list(WS_CALL_RE.finditer(text))
    else:
        matches = [
            match for match in HTTP_CALL_RE.finditer(text) if match.group(1).upper() == method
        ]
        matches.extend(
            match
            for match in METHOD_PATH_CALL_RE.finditer(text)
            if match.group(1).upper() == method
        )
    for match in matches:
        arg = _call_argument(text, match.end())
        if arg is not None:
            args.extend(_arg_candidates(arg, text))
    return args


def _arg_matches_route(arg: str, route: str) -> bool:
    paths = [route]
    if not route.startswith("/v1"):
        paths.append("/v1" + route)
    if not route.startswith("/v2"):
        paths.append("/v2" + route)
    return any(_route_pattern(path).search(arg) for path in paths)


def _cli_module_name(command: str) -> str:
    return _CLI_MODULE_OVERRIDES.get(command, "_" + command.replace("-", "_"))


def _imported_cli_names(text: str, module: str) -> list[str]:
    marker = f"from maistro.cli.{module} import"
    names: list[str] = []
    start = 0
    while True:
        index = text.find(marker, start)
        if index < 0:
            return names
        cursor = _skip_ws(text, index + len(marker))
        if cursor < len(text) and text[cursor] == "(":
            depth = 1
            cursor += 1
            begin = cursor
            while cursor < len(text) and depth:
                if text[cursor] == "(":
                    depth += 1
                elif text[cursor] == ")":
                    depth -= 1
                cursor += 1
            body = text[begin : cursor - 1]
        else:
            end = text.find("\n", cursor)
            body = text[cursor:] if end < 0 else text[cursor:end]
            cursor = len(text) if end < 0 else end
        for part in body.split(","):
            name = part.strip().split("#", 1)[0].strip()
            name = name.split(" as ", 1)[0].strip()
            if not name:
                continue
            if name.startswith("_") and not name.endswith("_main"):
                continue
            names.append(name)
        start = cursor


def _cli_driven(text: str, command: str) -> bool:
    if re.search(rf"""\.invoke\([^[\]]*\[\s*["']{re.escape(command)}["']""", text):
        return True
    if re.search(rf"""_cli\(\s*["']{re.escape(command)}["']""", text):
        return True
    module = _cli_module_name(command)
    if f"maistro.cli.{module}" in text and ".invoke(" in text:
        return True
    for name in _imported_cli_names(text, module):
        if re.search(rf"\b{re.escape(name)}\s*\(", text):
            return True
    return False


def _is_ui_test_file(path: Path) -> bool:
    name = path.name
    if name.startswith("test") and name.endswith(".py"):
        return True
    return ".test." in name or name.endswith((".spec.js", ".spec.ts", ".spec.jsx", ".spec.tsx"))


def _ui_test_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return [path for path in root.rglob("*") if path.is_file() and _is_ui_test_file(path)]


def _ui_driven(text: str) -> bool:
    if re.search(r"\bdrive_(?:live_)?canvas_ui\s*\(", text):
        return True
    return bool(re.search(r"page\.goto\([^)]*", text) and "canvas" in text.lower())


def _ui_evidence(roots: list[Path]) -> list[str]:
    hits: list[str] = []
    for root in roots:
        for path in _ui_test_files(root):
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            if _ui_driven(text):
                hits.append(_rel_evidence(path, root))
    return sorted(set(hits))


def _tui_driven(text: str, needle: str) -> bool:
    if needle == "builders":
        return bool(re.search(r"""\.invoke\([^[\]]*\[\s*["']builders["']""", text)) or (
            "builders_main(" in text
        )
    if needle == "launch tui":
        return bool(re.search(r"""\[["']launch["']\s*,\s*["']tui["']""", text)) or (
            "launch_tui(" in text
        )
    return False


def _rel_evidence(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path.relative_to(root))


def _evidence_for(
    needle: str,
    roots: list[Path],
    *,
    kind: str,
    method: str | None = None,
) -> list[str]:
    hits: list[str] = []
    for root in roots:
        for path, text in _corpus(root):
            matched = False
            if kind == "api":
                if method is None:
                    continue
                matched = any(
                    _arg_matches_route(arg, needle) for arg in _cached_http_args(path, text, method)
                )
            elif kind == "cli":
                matched = _cli_driven(text, needle)
            elif kind == "tui":
                matched = _tui_driven(text, needle)
            if matched:
                hits.append(_rel_evidence(path, root))
    return sorted(set(hits))


def _cli_commands() -> list[str]:
    text = CLI_INIT.read_text(encoding="utf-8")
    commands = re.findall(r'app\.command\(\s*"([^"]+)"', text)
    groups = re.findall(r'add_typer\([^,]+,\s*name="([^"]+)"\)', text)
    return [*commands, *groups]


def _server_routes() -> list[tuple[str, str]]:
    files = [path for path in SERVER_ROOT.rglob("*.py") if path.is_file()]
    prefixes: dict[str, str] = {}
    parents: dict[str, str] = {}
    file_routes: dict[str, list[tuple[str, str]]] = {}
    stems = {path.stem for path in files}
    for path in files:
        text = path.read_text(encoding="utf-8")
        prefixes[path.stem] = _api_router_prefix(text)
        file_routes[path.stem] = [
            (method.upper() if method != "websocket" else "WEBSOCKET", route)
            for method, route in ROUTE_RE.findall(text)
        ]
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

    routes: set[tuple[str, str]] = set()
    for stem, items in file_routes.items():
        prefix = composed_prefix(stem)
        for method, item in items:
            routes.add((method, _join_paths(prefix, item)))
    return sorted(routes)


def _launch_tui_shipped(root: Path) -> bool:
    path = root / "packages/maistro-core/src/maistro/cli/_launch.py"
    if not path.is_file():
        return False
    return "coming soon" not in path.read_text(encoding="utf-8").lower()


def build_ledger(root: Path) -> dict[str, Any]:
    key = root.resolve()
    cached = _LEDGERS.get(key)
    if cached is not None:
        return cached
    surfaces: list[dict[str, Any]] = []
    core_tests = [CORE_TESTS, root / "tests"]
    for command in _cli_commands():
        surfaces.append(
            {
                "id": f"cli.{command}",
                "kind": "cli",
                "shipped": True,
                "evidence": _evidence_for(command, core_tests, kind="cli"),
            }
        )
    surfaces.append(
        {
            "id": "tui.builders",
            "kind": "tui",
            "shipped": (root / "packages/maistro-core/src/maistro/cli/_builders_tui.py").is_file(),
            "evidence": _evidence_for("builders", [CORE_TESTS], kind="tui"),
        }
    )
    surfaces.append(
        {
            "id": "tui.launch",
            "kind": "tui",
            "shipped": _launch_tui_shipped(root),
            "evidence": _evidence_for("launch tui", [CORE_TESTS], kind="tui"),
        }
    )
    for method, route in _server_routes():
        surfaces.append(
            {
                "id": f"api.server:{method} {route}",
                "kind": "api",
                "shipped": True,
                "evidence": _evidence_for(route, [SERVER_TESTS], kind="api", method=method),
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
    surfaces.append(
        {
            "id": "ui.canvas",
            "kind": "ui",
            "shipped": CANVAS_UI.is_dir(),
            "evidence": _ui_evidence([CANVAS_UI, root / "tests"]),
        }
    )
    ledger = {"schema": 1, "surfaces": surfaces}
    _LEDGERS[key] = ledger
    return ledger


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
