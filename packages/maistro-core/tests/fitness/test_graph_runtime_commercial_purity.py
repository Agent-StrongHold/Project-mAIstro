"""Architecture fitness function: the graph runtime stays commercially pure.

Issue #2726 ([M7][B8], acceptance criterion 5 — "record exact evidence and
economics, no graph-runtime commercial dependency") and its parent epic #2704
(acceptance criterion 7 — "No commercial dependencies in graph runtime") name
one structural invariant that certification can execute *before* the B1-B7
production path exists. Every prior B8 round re-verified it by hand with a
grep; a hand-run grep is not an executable negative test, which the issue's
definition of done requires. This module makes it one.

What is forbidden, precisely
----------------------------
Any import, at any scope (module level, guarded, function-local or under
``TYPE_CHECKING`` — a dependency is a dependency), inside ``maistro.graph``
of a module whose path names the M7 commercial surface:

- a snake_case word from ``_COMMERCIAL_WORDS`` (referral, reward, payout,
  billing, invoice, subscription, chargeback, adoption, trial, entitlement,
  commercial, credit, coin, promotion, ...), or a ``referr`` stem
  (referral / referrals / referrer / referring); or
- an exact path in ``_COMMERCIAL_MODULES`` whose name does not say so:
  ``maistro.protocols.coins`` is the #827 coin-ledger *billing*-identity
  surface (ADR-100826-c0e1). It is consumed by the Agent layer
  (``maistro.agents.base``, ``maistro.agents.factory``), never by the graph
  runtime, and B7 (#2723) keeps it that way.

What is deliberately *not* forbidden
------------------------------------
- ``maistro.quota.rate_profile`` / ``maistro.quota.usage_log`` — the provider
  quota ledger, which ADR-100826-c0e1 and B7 acceptance criterion 4 ("provider
  quota ledger remains distinct") keep separate from commercial settlement.
- ``maistro.governance.promotion`` — candidate → active promotion of reusable
  definitions (ADR-082926-65bf, M4-A9), not tenant trial promotion. It matches
  the vocabulary by name, so it is an explicit, existence-checked exemption.
- ``maistro.credentials.*`` and ``maistro.integrations.coinswarm`` — matched
  only as whole snake_case words, so neither trips the ``credit``/``coin`` rule.
- ``settle_open_node_run`` and the canonical "settled" NodeRun state — names
  and states, not module paths; and "settlement" is also the M3 external
  interaction term (A8, B3), so it is not a reliable commercial marker here.

The detector is AST-based, so a docstring or comment that mentions "trial" or
"referral" cannot produce a false violation, and a planted-violation test
proves the detector itself fails on regressions rather than passing vacuously.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

_SRC_ROOT = Path(__file__).resolve().parents[3] / "maistro-core" / "src"
_CORE_SRC = _SRC_ROOT / "maistro"
_GRAPH_SRC = _CORE_SRC / "graph"

#: Words that name the M7 commercial surface when they appear as a whole
#: snake_case word in an imported module path. Drawn from epic #2704 and the
#: B1-B8 slice titles: invitation -> trial -> paid -> full month -> reward.
_COMMERCIAL_WORDS = frozenset(
    {
        "referral",
        "referrals",
        "referrer",
        "referrers",
        "reward",
        "rewards",
        "payout",
        "payouts",
        "billing",
        "invoice",
        "invoices",
        "subscription",
        "subscriptions",
        "chargeback",
        "chargebacks",
        "adoption",
        "trial",
        "trials",
        "entitlement",
        "entitlements",
        "commercial",
        "credit",
        "credits",
        "coin",
        "coins",
        "promotion",
        "promotions",
    }
)

#: Stems that cover a word family without listing every member.
_COMMERCIAL_STEMS = ("referr",)

#: Exact commercial module paths whose names do not say what they are.
_COMMERCIAL_MODULES = frozenset({"maistro.protocols.coins"})

#: Exact paths that match the vocabulary by name but are not commercial.
#: Each must exist as a module; a stale exemption is itself a violation.
_ALLOWED_MODULES = frozenset({"maistro.governance.promotion"})


def _iter_python_files(root: Path) -> list[Path]:
    return [p for p in sorted(root.rglob("*.py")) if "__pycache__" not in p.parts]


def _module_name(path: Path, package_root: Path) -> str:
    """Dotted name of ``path`` relative to ``package_root`` (``__init__`` = package)."""
    parts = list(path.relative_to(package_root).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _resolve_relative(
    importer: Path, package_root: Path, level: int, module: str | None
) -> str | None:
    """Absolute dotted path of a relative ``from ...x import y`` in ``importer``.

    ``level`` counts dots: ``from . import a`` is 1 and names the importer's own
    package; ``from ...protocols.coins`` in ``maistro/graph/nodes/x.py`` is 3
    and resolves to ``maistro.protocols.coins``. Walking past the top of
    ``package_root`` yields no name we can judge, so it returns ``None`` rather
    than guessing.
    """
    parts = _module_name(importer, package_root).split(".")
    # A module's package is one below the file; a package's ``__init__`` *is*
    # the package. ``level`` dots then go up ``level - 1`` further.
    package = parts if importer.name == "__init__.py" else parts[:-1]
    up = level - 1
    if up > len(package):
        return None
    base = package[: len(package) - up] if up else package
    resolved = [*base, *module.split(".")] if module else base
    return ".".join(resolved) if resolved else None


def _imported_modules(path: Path, package_root: Path) -> list[tuple[int, str]]:
    """``(lineno, dotted module)`` for every import in ``path``, at any scope."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = (
                node.module
                if node.level == 0
                else _resolve_relative(path, package_root, node.level, node.module)
            )
            if module is not None:
                found.append((node.lineno, module))
                # ``from maistro import referral`` depends on maistro.referral,
                # not just maistro. Judge the original name, never its alias.
                # Star imports expose no named child; the parent is still checked.
                # Members of an explicitly allowed module keep its exemption;
                # this does not exempt directly imported descendant modules.
                if module not in _ALLOWED_MODULES:
                    found.extend(
                        (node.lineno, f"{module}.{alias.name}")
                        for alias in node.names
                        if alias.name != "*"
                    )
    return found


def _is_commercial(module: str) -> bool:
    """Whether ``module`` names the M7 commercial surface."""
    if module in _ALLOWED_MODULES:
        return False
    if any(module == exact or module.startswith(f"{exact}.") for exact in _COMMERCIAL_MODULES):
        return True
    for segment in module.split("."):
        for word in segment.split("_"):
            if word in _COMMERCIAL_WORDS or word.startswith(_COMMERCIAL_STEMS):
                return True
    return False


def _violations(scan_root: Path, package_root: Path) -> list[str]:
    """``path:line imports module`` for every commercial import under ``scan_root``.

    Files are read from ``scan_root``; relative imports are resolved against
    ``package_root`` (the ``src`` directory) so they judge as absolute names.
    """
    found: list[str] = []
    for py in _iter_python_files(scan_root):
        for lineno, module in _imported_modules(py, package_root):
            if _is_commercial(module):
                found.append(f"{py.relative_to(scan_root)}:{lineno} imports {module}")
    return found


def _module_file(root: Path, module: str) -> Path:
    """The file an exact dotted ``module`` should live in under ``root``."""
    base = root.joinpath(*module.split("."))
    return base / "__init__.py" if base.is_dir() else base.with_suffix(".py")


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_graph_runtime_has_no_commercial_dependency() -> None:
    """``maistro.graph`` imports no referral, reward, trial, billing or coin module.

    Epic #2704 AC7 / B8 AC5 / B7 scope all require commercial logic to stay out
    of the core graph runtime. The graph runtime may use the provider quota
    ledger and the candidate-promotion contract; it may not reach the adoption
    funnel, referral attribution, reward qualification or settlement.
    """
    assert _GRAPH_SRC.is_dir(), f"expected graph runtime at {_GRAPH_SRC}"
    violations = _violations(_GRAPH_SRC, _SRC_ROOT)
    assert not violations, "maistro.graph commercial dependency violation(s):\n" + "\n".join(
        violations
    )
    # An exemption for a module that no longer exists is a stale free pass.
    for module in sorted(_ALLOWED_MODULES):
        assert _module_file(_SRC_ROOT, module).is_file(), (
            f"allowed module {module} no longer exists; remove the exemption or update it"
        )


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
def test_fitness_detector_catches_a_planted_commercial_import(tmp_path: Path) -> None:
    """The detector itself fails on planted regressions and spares legitimate imports."""
    root = tmp_path / "src"
    graph = root / "maistro" / "graph" / "nodes"
    graph.mkdir(parents=True)

    (graph / "offender.py").write_text(
        "from maistro.workspaces.referral_attribution import record_referral\n", encoding="utf-8"
    )
    (graph / "reward.py").write_text("import maistro.policy.trial\n", encoding="utf-8")
    (graph / "coins.py").write_text(
        "from maistro.protocols.coins import charge_usage\n", encoding="utf-8"
    )
    (graph / "sub.py").write_text(
        "from maistro.protocols.coins.adapter import Adapter\n", encoding="utf-8"
    )
    # A dependency does not stop being one because it sits behind a guard or
    # inside a function.
    (graph / "guarded.py").write_text(
        "def go():\n    try:\n        from backend.services.referral_ledger import settle\n"
        "    except ImportError:\n        settle = None\n    return settle\n",
        encoding="utf-8",
    )
    (graph / "typed.py").write_text(
        "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n"
        "    from maistro.billing.invoices import Invoice\n",
        encoding="utf-8",
    )
    # A relative import that climbs out of the graph package is still a
    # dependency on whatever it lands on.
    (graph / "relative.py").write_text(
        "from ...protocols.coins import CoinLedger\n", encoding="utf-8"
    )

    innocent = (
        '"""Prose that says trial, referral, reward and payout changes nothing."""\n'
        "from maistro.quota.usage_log import UsageLog\n"
        "from maistro.quota.rate_profile import RateProfile\n"
        "from maistro.governance.promotion import promote_audited\n"
        "from maistro.credentials.router import CredentialRouter\n"
        "import maistro.integrations.coinswarm\n"
        "from maistro.runs.lifecycle import settle_open_node_run\n"
        "from maistro.extensions.attribution import ExtensionAttribution\n"
    )
    (graph / "innocent.py").write_text(innocent, encoding="utf-8")

    scan_root = root / "maistro" / "graph"
    violations = _violations(scan_root, root)
    flagged = {line.split(":")[0] for line in violations}
    assert flagged == {
        "nodes/offender.py",
        "nodes/reward.py",
        "nodes/coins.py",
        "nodes/sub.py",
        "nodes/guarded.py",
        "nodes/typed.py",
        "nodes/relative.py",
    }, violations
    assert "nodes/innocent.py" not in flagged, violations
    assert "nodes/relative.py:1 imports maistro.protocols.coins" in violations
    assert "nodes/guarded.py:3 imports backend.services.referral_ledger" in violations

    # The vocabulary is matched as whole snake_case words, not substrings.
    assert _is_commercial("maistro.workspaces.referral_attribution")
    assert _is_commercial("maistro.policy.trial")
    assert _is_commercial("maistro.billing.invoices")
    assert _is_commercial("maistro.referrer")
    assert not _is_commercial("maistro.credentials.router")
    assert not _is_commercial("maistro.integrations.coinswarm")
    assert not _is_commercial("maistro.quota.usage_log")
    assert not _is_commercial("maistro.runs.lifecycle")


@pytest.mark.contract("boundary")
@pytest.mark.scope("unit")
@pytest.mark.parametrize(
    ("importer", "source", "expected"),
    [
        ("engine.py", "from maistro import referral as ref", "maistro.referral"),
        (
            "engine.py",
            "from maistro.protocols import coins as ledger",
            "maistro.protocols.coins",
        ),
        ("engine.py", "from .. import adoption", "maistro.adoption"),
        ("engine.py", "from ..protocols import coins", "maistro.protocols.coins"),
        ("nodes/engine.py", "from ... import referral", "maistro.referral"),
        ("__init__.py", "from .. import referral", "maistro.referral"),
    ],
)
def test_fitness_detector_checks_from_import_children(
    tmp_path: Path, importer: str, source: str, expected: str
) -> None:
    """Parent-module syntax and aliases cannot hide a commercial dependency."""
    root = tmp_path / "src"
    graph = root / "maistro" / "graph"
    path = graph / importer
    path.parent.mkdir(parents=True)
    path.write_text(source + "\n", encoding="utf-8")
    (graph / "innocent.py").write_text(
        "from maistro.quota import usage_log\n"
        "from maistro.governance import promotion\n"
        "from ..integrations import coinswarm\n",
        encoding="utf-8",
    )

    assert _violations(graph, root) == [f"{importer}:1 imports {expected}"]
