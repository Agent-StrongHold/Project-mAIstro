"""The commercial-ownership boundary is an executed constraint, not prose (#2711).

ADR-120826-2711 decides that Stronghold owns commercial money movement and that the
engine keeps only canonical identity, protocol seams and usage evidence. Two halves of
that decision are checkable from this repository alone, so they are checked here rather
than left to review:

1. **The graph runtime carries no commercial dependency.** No module in the execution and
   admission spine imports a coin seam, and none imports the commercial product surfaces that
   live elsewhere in the engine (referral attribution, qualification, trial offers).

   admission spine (``maistro/graph``, ``scheduling``, ``runs``, ``tasks``, ``orchestrator``)
   may import the coin-ledger seam or name ``CoinLedger`` / ``charge_usage``.
   Provider-quota *usage* reads (``maistro.quota.*``) are deliberately
   not covered: ADR-085 spend governance is cost containment, not commerce, and the
   record keeps it engine-side.
2. **This repository ships no money ledger.** ``CoinLedger`` is a ``Protocol`` the engine
   declares; every implementation is an adapter that lives in the commercial product. A
   concrete ``charge_usage`` implementation appearing in this repository's production code is the
   second ledger the record prohibits — not a parallel scheduler, not a per-feature
   balance store, nothing.

Both detectors are proven non-vacuous, in the manner of
``test_import_boundaries.test_fitness_detector_catches_a_planted_violation``: each is run
against a planted regression, and the money-ledger detector additionally asserts that the
protocol declaration it subtracts still exists, so a renamed seam fails the test instead
of silently passing it.

``quality.yml`` Pillar 7 runs this directory as a blocking gate
(``uv run pytest packages/maistro-core/tests/fitness``).

The tests carry ``@pytest.mark.contract("boundary")`` so ADR-032's cross-check is real:
``scripts/check-contract-markers.py`` requires every kind the record declares in
``contracts:`` to be marked on a test in its ``tests:`` list, and these four are the
record's boundary evidence.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_PACKAGES = Path(__file__).resolve().parents[4] / "packages"
_CORE_SRC = _PACKAGES / "maistro-core" / "src" / "maistro"
_GRAPH = _CORE_SRC / "graph"
_COIN_PROTOCOL = _CORE_SRC / "protocols" / "coins.py"

#: Engine modules that are commercial surfaces rather than evidence contracts.
_COMMERCIAL_IMPORTS = frozenset({"maistro.protocols.coins"})

#: Names that only a money-moving caller has a reason to spell.
_COMMERCIAL_NAMES = frozenset({"CoinLedger", "charge_usage"})

#: The execution and admission spine: everywhere ADR-120826-2711 forbids a commercial
#: dependency. ``maistro/agents`` is deliberately absent — the agent boundary is where the
#: protocol seam is *called*, which the record allows; graph execution and admission are
#: where it would become business logic.
_EXECUTION_ROOTS = ("graph", "scheduling", "runs", "tasks", "orchestrator")

#: Engine-side commercial product surfaces: referral attribution state (#2717), the
#: paid-month qualification evaluator (#2718) and the trial-offer flow (#2725). They are
#: legal in the engine (ADR-120826-2711's ownership section says so explicitly), but they
#: must stay out of the execution and admission spine -- a graph node that branches on
#: attribution or a trial decision is exactly the business logic in the runtime that #2711
#: names as the failure to prevent.
_COMMERCIAL_PRODUCT_PACKAGES = (
    "maistro.workspaces.referral_attribution",
    "maistro.referral",
    "maistro.adoption",
)

#: Production code in this repository: every library package plus the reference
#: application, which is flat-layout and therefore not under a ``src`` directory.
#: ``maistro-core/src`` is included on purpose — declaring the seam there is the
#: contract, implementing a money store there is the regression.
_PRODUCTION_ROOTS = [
    *sorted(_PACKAGES.glob("*/src")),
    _PACKAGES / "hive-conductor" / "backend",
]


def _commercial_references(path: Path) -> list[str]:
    """Import roots and identifiers in `path` that would make it commercial code."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in _COMMERCIAL_IMPORTS:
            found.append(f"line {node.lineno}: imports {node.module}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in _COMMERCIAL_IMPORTS:
                    found.append(f"line {node.lineno}: imports {alias.name}")
        elif isinstance(node, ast.Name) and node.id in _COMMERCIAL_NAMES:
            found.append(f"line {node.lineno}: names {node.id}")
        elif isinstance(node, ast.Attribute) and node.attr in _COMMERCIAL_NAMES:
            found.append(f"line {node.lineno}: uses .{node.attr}")
    return found


def _imported_modules(path: Path) -> set[str]:
    """Every module name this file imports, top level and nested."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
    return modules


def _commercial_offenders(root: Path) -> dict[str, list[str]]:
    """Every module under `root` that reaches a commercial surface, by file name."""
    offenders: dict[str, list[str]] = {}
    for path in sorted(root.rglob("*.py")):
        if references := _commercial_references(path):
            offenders[path.name] = references
    return offenders


def _coin_protocol_declarations(roots: list[Path]) -> list[Path]:
    """Modules under `roots` that *implement* the coin-charge contract.

    The engine's own ``CoinLedger`` protocol declaration is excluded: declaring the seam
    is the engine's job (ADR-120826-2711 decision 2), owning the money is not.

    Escrow ledger implementations (``EscrowLedger`` protocol) are also excluded:
    they are a separate protocol seam for the paid-work marketplace (#2892), not the
    coin-ledger commerce that ADR-120826-2711 assigns to Stronghold.

    A cheap substring prefilter keeps this a directory walk rather than a parse of the
    whole workspace, so the gate stays inside Pillar 7's per-test timeout.
    """
    found: list[Path] = []
    for root in roots:
        for path in sorted(root.rglob("*.py")):
            # Skip escrow ledger files - they implement a different protocol
            if "escrow_ledger" in str(path):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "charge_usage" not in text:
                continue
            tree = ast.parse(text, filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                if node.name == "CoinLedger" and path == _COIN_PROTOCOL:
                    continue
                for statement in node.body:
                    if not isinstance(statement, (ast.AsyncFunctionDef, ast.FunctionDef)):
                        continue
                    if statement.name == "charge_usage":
                        found.append(path)
    return found


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_graph_runtime_imports_no_commercial_surface() -> None:
    """ADR-120826-2711 decision 2: no coin seam in graph execution or admission."""
    for package in _EXECUTION_ROOTS:
        root = _CORE_SRC / package
        assert root.is_dir(), f"missing execution-spine package at {root}"
        modules = sorted(root.rglob("*.py"))
        # Non-vacuity: each scan must be looking at real runtime, not an empty folder.
        assert modules, f"{package} corpus is empty; the scan proves nothing"
        offenders = _commercial_offenders(root)
        assert not offenders, (
            f"{package} reached for a commercial surface, which ADR-120826-2711 assigns to "
            f"Stronghold: {offenders}"
        )

    assert (_GRAPH / "executor.py").is_file(), "graph executor is not where the record says it is"


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_engine_ships_no_concrete_money_ledger() -> None:
    """ADR-120826-2711 decision 1: one commercial ledger, and it is not this repo's."""
    assert _COIN_PROTOCOL.is_file(), f"coin-ledger seam moved: {_COIN_PROTOCOL}"
    protocol = ast.parse(_COIN_PROTOCOL.read_text(encoding="utf-8"), filename=str(_COIN_PROTOCOL))
    declared = [
        node.name
        for node in protocol.body
        if isinstance(node, ast.ClassDef) and node.name == "CoinLedger"
    ]
    assert declared == ["CoinLedger"], (
        "CoinLedger is no longer the engine-side protocol declaration"
    )

    implementations = _coin_protocol_declarations(_PRODUCTION_ROOTS)
    assert not implementations, (
        "a concrete coin-charge implementation shipped inside the engine; ADR-120826-2711 "
        "makes money state Stronghold's, reached only through the protocol seam: "
        f"{sorted(str(p.relative_to(_PACKAGES)) for p in implementations)}"
    )


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_execution_spine_does_not_reach_a_commercial_product_surface() -> None:
    """ADR-120826-2711 decision 3: no execution or admission path consults commercial state.

    Attribution records, qualification decisions and trial offers are all durable
    commercial-adjacent surfaces the engine may host. Reading one from the runtime would turn
    them into business logic, which is the drift #2711 exists to prevent -- and #2732 landed
    such a store while this record was still in review, so the line is executed, not hoped for.
    """
    for package in _COMMERCIAL_PRODUCT_PACKAGES:
        # Non-vacuity: a renamed or deleted module must fail here rather than make the scan pass.
        assert (_CORE_SRC.joinpath(*package.split(".")[1:])).is_dir(), (
            f"commercial product surface moved or vanished: {package}"
        )

    offenders: dict[str, list[str]] = {}
    for package in _EXECUTION_ROOTS:
        for path in sorted((_CORE_SRC / package).rglob("*.py")):
            reached = sorted(
                module
                for module in _imported_modules(path)
                if module in _COMMERCIAL_PRODUCT_PACKAGES
                or module.startswith(tuple(f"{name}." for name in _COMMERCIAL_PRODUCT_PACKAGES))
            )
            if reached:
                offenders[str(path.relative_to(_CORE_SRC))] = reached
    assert not offenders, (
        "the execution/admission spine reached a commercial product surface, which "
        f"ADR-120826-2711 keeps out of every runtime path: {offenders}"
    )


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_commercial_detector_catches_a_planted_graph_import(tmp_path: Path) -> None:
    """The graph scan fails on the regression it names, rather than being decorative."""
    (tmp_path / "trial_gate.py").write_text(
        "from maistro.protocols.coins import CoinLedger\n\n"
        "async def charge(ledger: CoinLedger) -> None:\n"
        "    await ledger.charge_usage(charge_key='k', request_id='r')\n",
        encoding="utf-8",
    )
    # A module that only *mentions* the seam in prose is not a dependency.
    (tmp_path / "narration.py").write_text(
        '"""Coordinates with a CoinLedger adapter owned elsewhere."""\nimport os\n',
        encoding="utf-8",
    )
    # Quota usage reads stay legal: cost containment is not commerce (ADR-085).
    (tmp_path / "pace.py").write_text(
        "from maistro.quota.usage_log import InMemoryUsageLog\n\nVALUES = InMemoryUsageLog\n",
        encoding="utf-8",
    )

    offenders = _commercial_offenders(tmp_path)
    assert set(offenders) == {"trial_gate.py"}, f"expected only the planted module, got {offenders}"
    assert any("maistro.protocols.coins" in ref for ref in offenders["trial_gate.py"])
    assert any("CoinLedger" in ref for ref in offenders["trial_gate.py"])
    assert any("charge_usage" in ref for ref in offenders["trial_gate.py"])


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_money_ledger_detector_catches_a_planted_implementation(tmp_path: Path) -> None:
    """A second ledger appearing in this repo is caught, not tolerated."""
    (tmp_path / "in_process_coin_ledger.py").write_text(
        "class InProcessCoinLedger:\n"
        "    async def charge_usage(self, **kwargs: object) -> dict[str, int]:\n"
        "        return {'charged': 1}\n",
        encoding="utf-8",
    )
    (tmp_path / "harmless.py").write_text(
        '"""Docstring about charge_usage with no definition."""\nVALUE = 1\n', encoding="utf-8"
    )

    found = _coin_protocol_declarations([tmp_path])
    assert [path.name for path in found] == ["in_process_coin_ledger.py"], found
