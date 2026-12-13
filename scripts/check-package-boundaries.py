#!/usr/bin/env python3
"""Gate: install, lanes, evolve and RSI cannot import each other's internals (#2832).

The Factory composes four satellite surfaces — install (``maistro_bootstrap``),
the lane admission-control surface (``maistro.tasks.lanes``), Evolve
(``maistro_evolve``) and RSI (``maistro_rsi``) — and the quality practice
#2832 adopts says their coupling is composition-root work, not internment:
none of the four may reach into another's internals. A surface may import a
sibling's *public* face (the bare package import, e.g. ``import
maistro_evolve``); reaching a dotted submodule (``maistro_evolve.cycle``) or
a submodule named in a ``from`` import is an internal import and is refused.

The rule is a ratchet with a banked start, not an aspiration: the edges RSI
already had into Evolve's and install's internals when this gate landed are
recorded verbatim in ``BANKED`` (a multiset — duplicate rows are intentional,
so never pass its lists through ``set()``). The check runs in both directions:

- a scanned edge absent from the bank is a **new violation** — fail;
- a banked row the scan no longer finds is **stale** — fail until pruned, so
  the bank cannot hold slack a later regression would spend.

``lanes`` is stricter on both sides because it is a core module, not a
package with a public face: any import of ``maistro.tasks.lanes`` from the
satellites, and any import of a satellite from lanes itself, is a violation
with no bank (none existed when this gate landed).

Pure AST over ``import``/``from ... import`` statements; string-form dynamic
imports are not scanned, like the repo's other import gates. Exit 0 clean,
exit 1 with the offending edges named.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: The four surfaces: their module root (package dir) and the dotted module
#: name that root provides. ``lanes`` names its single module file.
PACKAGES: dict[str, str] = {
    "install": "maistro_bootstrap",
    "evolve": "maistro_evolve",
    "rsi": "maistro_rsi",
}
LANES_MODULE = "maistro.tasks.lanes"

#: Frozen multiset of the internal-import edges that existed when the gate
#: landed (from_surface|to_surface|file|module). May only shrink.
BANKED: list[str] = [
    "rsi|evolve|__main__.py|maistro_evolve.benchmarks.calibration",
    "rsi|evolve|__main__.py|maistro_evolve.benchmarks.calibration",
    "rsi|evolve|__main__.py|maistro_evolve.cycle",
    "rsi|evolve|__main__.py|maistro_evolve.doc_regression",
    "rsi|evolve|__main__.py|maistro_evolve.harness",
    "rsi|evolve|__main__.py|maistro_evolve.population",
    "rsi|evolve|__main__.py|maistro_evolve.providers.openai_compatible",
    "rsi|evolve|autorun.py|maistro_evolve.tournament",
    "rsi|evolve|autorun.py|maistro_evolve.types",
    "rsi|evolve|benchmarks/swebench_pro.py|maistro_evolve.benchmarks.prompt_builder",
    "rsi|evolve|benchmarks/swebench_pro.py|maistro_evolve.benchmarks.scoring",
    "rsi|evolve|benchmarks/swebench_pro.py|maistro_evolve.types",
    "rsi|evolve|candidate_fitness.py|maistro_evolve._candidate_env",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.assertion_strength",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.code_quality",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.coverage_gate",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.doc_regression",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.improvement",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.mutation_probe",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.scenario_objective",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.scorecard",
    "rsi|evolve|candidate_fitness.py|maistro_evolve.tdd_gate",
    "rsi|evolve|cli.py|maistro_evolve.tournament",
    "rsi|evolve|cli.py|maistro_evolve.types",
    "rsi|evolve|code_fixer.py|maistro_evolve.coverage_gate",
    "rsi|evolve|evolve_bridge.py|maistro_evolve.code_rsi",
    "rsi|evolve|evolve_bridge.py|maistro_evolve.cycle",
    "rsi|evolve|evolve_bridge.py|maistro_evolve.diversity",
    "rsi|evolve|evolve_bridge.py|maistro_evolve.fixer_genome",
    "rsi|evolve|evolve_bridge.py|maistro_evolve.harness",
    "rsi|evolve|evolve_bridge.py|maistro_evolve.population",
    "rsi|evolve|evolve_bridge.py|maistro_evolve.types",
    "rsi|evolve|fail_first.py|maistro_evolve.scorecard",
    "rsi|evolve|fail_first.py|maistro_evolve.tdd_gate",
    "rsi|evolve|harness_adapter.py|maistro_evolve.types",
    "rsi|evolve|harvest.py|maistro_evolve.scorecard",
    "rsi|evolve|local_loop.py|maistro_evolve._candidate_env",
    "rsi|evolve|local_loop.py|maistro_evolve.coverage_gate",
    "rsi|evolve|local_loop.py|maistro_evolve.crossover",
    "rsi|evolve|local_loop.py|maistro_evolve.cycle",
    "rsi|evolve|local_loop.py|maistro_evolve.diversity",
    "rsi|evolve|local_loop.py|maistro_evolve.fitness",
    "rsi|evolve|local_loop.py|maistro_evolve.hyper_mutator",
    "rsi|evolve|local_loop.py|maistro_evolve.hyper_mutator",
    "rsi|evolve|local_loop.py|maistro_evolve.improvement",
    "rsi|evolve|local_loop.py|maistro_evolve.tournament",
    "rsi|evolve|promotion_review.py|maistro_evolve.improvement",
    "rsi|evolve|runner.py|maistro_evolve.harness",
    "rsi|evolve|runner.py|maistro_evolve.tournament",
    "rsi|evolve|runner.py|maistro_evolve.types",
    "rsi|evolve|sandbox/local.py|maistro_evolve._candidate_env",
    "rsi|evolve|scout.py|maistro_evolve.improvement",
    "rsi|evolve|test_inventory.py|maistro_evolve._candidate_env",
    "rsi|install|__main__.py|maistro_bootstrap.builders.responses_callable",
    "rsi|install|contained_validation.py|maistro_bootstrap.builders.container_sandbox",
    "rsi|install|contained_validation.py|maistro_bootstrap.builders.container_sandbox",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.agent_loop",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.container_sandbox",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.container_sandbox",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.responses_callable",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.responses_callable",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.responses_callable",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.responses_callable",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.sandbox",
    "rsi|install|local_loop.py|maistro_bootstrap.builders.session",
]


def _iter_python_files(root: Path) -> Iterator[Path]:
    yield from sorted(root.rglob("*.py"))


def _surface_of(path: Path) -> tuple[str, Path] | None:
    """Attribute a file to a surface and its module-root directory.

    The module root is the closest ancestor directory named after the
    package (``packages/maistro-evolve/src/maistro_evolve/cycle.py`` and a
    synthetic tree's ``tmp/maistro_evolve/cycle.py`` both attribute to
    ``evolve``); ``lanes`` is attributed by its module path. The row's file
    column is relative to that module root, so a row is stable no matter
    where the scanned tree hangs.
    """
    resolved = path.resolve()
    if resolved.name == "lanes.py" and resolved.parent.name == "tasks":
        return "lanes", path
    for surface, pkg in PACKAGES.items():
        parts = resolved.parts
        for position in range(len(parts) - 1, -1, -1):
            if parts[position] == pkg:
                return surface, Path(*parts[: position + 1])
    return None


def _submodule_index(root: Path) -> dict[str, set[str]]:
    """First-segment submodule names of each surface package under ``root``.

    Resolves ``from pkg import name``: a name is an internal module reach
    when a ``<name>.py`` or ``<name>/__init__.py`` exists under any package
    root named ``pkg`` in the scanned tree; otherwise it is a public name
    re-exported by the package face and allowed.
    """
    index: dict[str, set[str]] = {pkg: set() for pkg in PACKAGES.values()}
    for path in _iter_python_files(root):
        for pkg in index:
            parts = path.parts
            for position in range(len(parts) - 2, -1, -1):
                if parts[position] == pkg:
                    index[pkg].add(parts[position + 1].removesuffix(".py"))
                    break
    return index


def _module_reaches(path: Path, surface: str, index: dict[str, set[str]]) -> Iterator[str]:
    """The dotted modules one file's import statements reach.

    ``import pkg.x`` and ``from pkg.x import y`` reach ``pkg.x`` directly;
    ``from pkg import name`` reaches ``pkg.name`` only when ``name`` resolves
    to a real submodule in the scanned tree (a bare public name is the
    package face and is allowed).
    """
    try:
        tree = ast.parse(path.read_text(errors="ignore"))
    except SyntaxError:
        return
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
            if node.module in index:
                for alias in node.names:
                    if alias.name in index[node.module]:
                        yield f"{node.module}.{alias.name}"


def _is_satellite_reach_from_lanes(module: str) -> bool:
    return any(module == pkg or module.startswith(pkg + ".") for pkg in PACKAGES.values())


def scan(root: Path) -> list[str]:
    """Return the sorted edge rows found under ``root``.

    Each row is ``from_surface|to_surface|relative_file|imported_module``.
    Duplicate rows are kept: the bank is a multiset and so is the scan.
    """
    edges: list[str] = []
    index = _submodule_index(root)
    for path in _iter_python_files(root):
        attributed = _surface_of(path)
        if attributed is None:
            continue
        surface, module_root = attributed
        rel = _relative(path, module_root) if surface != "lanes" else "maistro/tasks/lanes.py"
        for module in _module_reaches(path, surface, index):
            if surface == "lanes":
                if _is_satellite_reach_from_lanes(module):
                    edges.append(f"lanes|satellite|{rel}|{module}")
                continue
            for other, pkg in PACKAGES.items():
                if other == surface:
                    continue
                if module.startswith(pkg + "."):
                    edges.append(f"{surface}|{other}|{rel}|{module}")
            if module == LANES_MODULE or module.startswith(LANES_MODULE + "."):
                edges.append(f"{surface}|lanes|{rel}|{module}")
    return sorted(edges)


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def compare(banked: list[str], scanned: list[str]) -> tuple[list[str], list[str]]:
    """Return (new_violations, stale_bank_rows), both sorted, both failing."""
    remaining = list(banked)
    new: list[str] = []
    for row in scanned:
        if row in remaining:
            remaining.remove(row)  # multiset consumption, duplicates respected
        else:
            new.append(row)
    return sorted(new), sorted(remaining)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scan-root",
        default=str(ROOT / "packages"),
        help="directory tree to scan (default: the repo's packages/ tree; the "
        "bank is applied only there — a custom root, e.g. a synthetic test "
        "tree, is judged edge-by-edge without the bank)",
    )
    args = parser.parse_args()
    scanned = scan(Path(args.scan_root))
    bank_applies = Path(args.scan_root).resolve() == (ROOT / "packages").resolve()
    if bank_applies:
        new, stale = compare(BANKED, scanned)
    else:
        new, stale = scanned, []
    if not new and not stale:
        print(
            f"ok: package boundaries hold ({len(BANKED)} banked edge(s) unchanged; "
            "install/lanes/evolve/RSI import no new internals)"
            if bank_applies
            else f"ok: package boundaries hold ({len(scanned)} internal-import edge(s) scanned)"
        )
        return 0
    for row in new:
        print(f"violation: {row} is not banked by check-package-boundaries.py", file=sys.stderr)
    for row in stale:
        print(f"stale bank row: {row} no longer scans; prune it from BANKED", file=sys.stderr)
    print(
        f"error: {len(new)} new internal-import edge(s), {len(stale)} stale bank row(s)",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
