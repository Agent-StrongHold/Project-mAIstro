#!/usr/bin/env python3
"""Enforce #2824: install wizard and coding loop do not import each other.

The maistro-bootstrap package currently holds two unrelated surfaces:
- install wizard (cli/session/schema/plan/...) — the product install contract
- builders coding loop (builders/*) — a retired coding agent loop

This check fails if any install-wizard module imports the builders loop, or if
any builders module imports the install-wizard surface. The builders package may
import itself and stdlib/third-party/maistro-core; it must not reach back into
the wizard modules.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packages" / "maistro-bootstrap" / "src" / "maistro_bootstrap"
BUILDERS_PREFIX = "maistro_bootstrap.builders"


def _iter_py_files(base: Path) -> list[Path]:
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _package_parts(path: Path) -> list[str]:
    """Return dotted package components for ``path`` (works for __init__.py and modules)."""
    return ["maistro_bootstrap", *path.relative_to(PKG).parent.parts]


def _resolve_import_from(node: ast.ImportFrom, package_parts: list[str]) -> list[str]:
    base: list[str] = []
    if node.level:
        drop = node.level - 1
        if drop <= len(package_parts):
            base = package_parts[: len(package_parts) - drop]
        if node.module:
            base = [*base, *node.module.split(".")]
    elif node.module:
        base = node.module.split(".")
    if not base:
        return []
    resolved = [".".join(base)]
    # Also record each imported name as a potential submodule
    # (e.g. "from maistro_bootstrap import builders" binds maistro_bootstrap.builders).
    for alias in node.names:
        if alias.name != "*":
            resolved.append(".".join([*base, alias.name]))
    return resolved


def _imports(module_path: Path) -> list[str]:
    try:
        tree = ast.parse(module_path.read_text(encoding="utf-8"))
    except SyntaxError as exc:
        raise SystemExit(f"SYNTAX ERROR: {module_path}: {exc}") from exc
    package_parts = _package_parts(module_path)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.extend(_resolve_import_from(node, package_parts))
    return found


def _is_builders(mod: str) -> bool:
    return mod == BUILDERS_PREFIX or mod.startswith(BUILDERS_PREFIX + ".")


def _collect_violations(install_files: list[Path], builder_files: list[Path]) -> list[str]:
    violations: list[str] = []
    for path in install_files:
        for mod in _imports(path):
            if _is_builders(mod):
                violations.append(f"INSTALL->LOOP: {path.relative_to(ROOT)} imports {mod}")
    for path in builder_files:
        for mod in _imports(path):
            if not (mod == "maistro_bootstrap" or mod.startswith("maistro_bootstrap.")):
                continue
            if _is_builders(mod):
                continue
            violations.append(f"LOOP->INSTALL: {path.relative_to(ROOT)} imports {mod}")
    return violations


def main() -> int:
    if not PKG.is_dir():
        print(f"SKIP: {PKG} not found")
        return 0

    install_files = [p for p in _iter_py_files(PKG) if "builders" not in p.parts]
    builder_files = _iter_py_files(PKG / "builders")
    violations = _collect_violations(install_files, builder_files)

    if violations:
        print("bootstrap boundary check FAILED (#2824):")
        for v in violations:
            print(f"  - {v}")
        print()
        print("Install wizard modules must not import maistro_bootstrap.builders.")
        print("Builders loop modules must not import install-wizard modules.")
        return 1

    print(
        f"bootstrap boundary OK: {len(install_files)} install modules, "
        f"{len(builder_files)} builders modules, no cross-imports."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
