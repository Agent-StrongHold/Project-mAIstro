"""Cross-package contract-version drift guard (epic #938 slice 2, gap G1).

The extension contract version — the version of the manifest schema, the
authority vocabulary and the range grammar an extension codes against — is
stated three times in this repository, once per party that speaks it:

- ``maistro_ext_sdk.contract.EXTENSION_CONTRACT_VERSION`` — the author's SDK,
  what a manifest is written and validated against;
- ``maistro.extensions.compat.CONTRACT_VERSION`` — the host, what a running
  MAIstro negotiates an installed extension's range against;
- ``maistro_ext_harness.contract.CONTRACT_VERSION`` — the conformance harness,
  what certifies an extension before an install lifecycle weighs it.

Each is a literal on purpose (ADR-100526-9c55: never derived from a package
version), and none may import the others (the SDK may not import the product;
the harness runtime is stdlib-only). So nothing in the code ties them
together, and one bumped alone silently splits the contract: a host left
behind refuses the manifests the SDK just started writing ("same-major floor
this host does not implement"), and a harness left behind certifies against a
schema the SDK no longer publishes.

Policy, recorded here because this module is where it is machine-checked:
**the three literals are one contract and move together, exactly.** If the
parties are ever meant to move independently, that is a policy change that
rewrites this module — never a drift that slips past it. Who bumps which
literal, in which order, and what else moves with a bump is documented next to
the ADR in ``docs/extensions/contract-version-bump-procedure.md``, which
names this file as its guard.

The scan is static (AST over the checkout) because the three packages do not
share an install: this suite runs with the harness and the product installed
but *not* the SDK, and the SDK suite the other way round. The source each
package ships is the one view that is identical in every CI job. A runtime
cross-check then proves the scanned file is the file Python executes.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest

#: packages/maistro-ext-harness/tests/ -> repository root.
REPO_ROOT = Path(__file__).resolve().parents[3]

THIS_TEST = "packages/maistro-ext-harness/tests/test_contract_version_drift.py"
BUMP_PROCEDURE_DOC = "docs/extensions/contract-version-bump-procedure.md"
CONTRACT_POLICY_ADR = (
    "docs/adr/ADR-100526-9c55-extension-contract-versioning-and-deprecation-policy.md"
)


@dataclass(frozen=True)
class ContractStatement:
    """One party's statement of the contract version: who, which file, which name."""

    party: str
    path: Path
    dotted: str
    name: str

    def where(self) -> str:
        return f"{_display(self.path)} (party: {self.party}; constant: `{self.name}`)"


def _display(path: Path) -> str:
    """Repo-relative when the path is inside the checkout, absolute otherwise."""
    try:
        return str(path.resolve().relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


#: The three statements, in the order the bump procedure moves them.
CONTRACT_STATEMENTS: tuple[ContractStatement, ...] = (
    ContractStatement(
        party="SDK (author side)",
        path=REPO_ROOT / "packages/maistro-ext-sdk/src/maistro_ext_sdk/contract.py",
        dotted="maistro_ext_sdk.contract",
        name="EXTENSION_CONTRACT_VERSION",
    ),
    ContractStatement(
        party="host (maistro.extensions.compat)",
        path=REPO_ROOT / "packages/maistro-core/src/maistro/extensions/compat.py",
        dotted="maistro.extensions.compat",
        name="CONTRACT_VERSION",
    ),
    ContractStatement(
        party="harness (maistro_ext_harness.contract)",
        path=REPO_ROOT / "packages/maistro-ext-harness/src/maistro_ext_harness/contract.py",
        dotted="maistro_ext_harness.contract",
        name="CONTRACT_VERSION",
    ),
)

#: The SDK publishes one value under two spellings; the short one must stay an
#: alias of the long one, never a second literal, or the SDK alone could split.
SDK_ALIAS = CONTRACT_STATEMENTS[0].path
SDK_ALIAS_NAME, SDK_ALIAS_TARGET = "CONTRACT_VERSION", "EXTENSION_CONTRACT_VERSION"

#: Trees swept for a *fourth* literal. ``maistro/conformance/`` is excluded on
#: purpose: its ``CONTRACT_VERSION`` versions a different contract
#: (``maistro.extension-conformance``, the shared family check suite), not the
#: extension manifest contract this module guards.
CONTRACT_TREES: tuple[Path, ...] = (
    REPO_ROOT / "packages/maistro-ext-sdk/src",
    REPO_ROOT / "packages/maistro-core/src/maistro/extensions",
    REPO_ROOT / "packages/maistro-ext-harness/src",
)

VERSION_SHAPE = r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$"


# ---------------------------------------------------------------------------
# the guard's primitives — pure over paths, so the negative controls below can
# drive them with fabricated modules
# ---------------------------------------------------------------------------


def module_level_assignments(tree: ast.Module, name: str) -> list[tuple[int, ast.expr]]:
    """Every module-level ``name = <expr>`` (plain or annotated), in source order.

    Only the module body is read: a rebinding inside a function or a class is
    a different name, and a conditional module-level rebinding shows up here
    as a second entry — which the caller refuses.
    """
    found: list[tuple[int, ast.expr]] = []
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == name for target in node.targets)
        ) or (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            assert node.value is not None
            found.append((node.lineno, node.value))
    return found


def read_contract_literal(statement: ContractStatement) -> tuple[str, int]:
    """The ``str`` literal ``statement.name`` is bound to at module level, and its line.

    Refuses, naming the file, every shape that could make the comparison
    meaningless: a missing file, a missing constant, a constant bound more than
    once, and anything that is not a plain string literal (a derivation, a
    call, a reference to another name — the contract version is a literal by
    policy, and this is where that policy is read rather than trusted).
    """
    assert statement.path.is_file(), (
        f"{_display(statement.path)}: the module stating the {statement.party} contract "
        "version is missing; if it moved, update "
        f"{THIS_TEST} (and {BUMP_PROCEDURE_DOC}) in the same change"
    )
    tree = ast.parse(statement.path.read_text(encoding="utf-8"), filename=str(statement.path))
    bindings = module_level_assignments(tree, statement.name)
    assert bindings, (
        f"{_display(statement.path)}: no module-level `{statement.name} = ...`; the "
        f"{statement.party} statement of the contract version disappeared"
    )
    assert len(bindings) == 1, (
        f"{_display(statement.path)}: `{statement.name}` is bound {len(bindings)} times at "
        f"module level (lines {[line for line, _ in bindings]}); the contract version must be "
        "one unconditional literal"
    )
    lineno, value = bindings[0]
    assert isinstance(value, ast.Constant) and isinstance(value.value, str), (
        f"{_display(statement.path)}:{lineno}: `{statement.name}` must be a string literal, "
        f"not {ast.dump(value)[:80]} — the contract version is never derived "
        "(ADR-100526-9c55)"
    )
    return value.value, lineno


def contract_version_drift(literals: Mapping[ContractStatement, tuple[str, int]]) -> list[str]:
    """Problems that make ``literals`` not one contract: malformed or disagreeing.

    Returns one human-readable line per problem, so a failure tells the author
    which file:line to fix and where the procedure is; an empty list means the
    statements agree. Deliberately not a bare equality: when two of three have
    moved, the laggard is the one to name, and when none agree every row is
    listed.
    """
    problems: list[str] = []
    for statement, (value, lineno) in literals.items():
        if not re.fullmatch(VERSION_SHAPE, value):
            problems.append(
                f"{_display(statement.path)}:{lineno}: `{statement.name} = {value!r}` is not a "
                "strict MAJOR.MINOR.PATCH contract version"
            )
    values = {value for value, _ in literals.values()}
    if len(values) > 1:
        # Majority rule only to pick the odd rows out; any split is a failure.
        counts = {value: sum(1 for v, _ in literals.values() if v == value) for value in values}
        agreed = max(counts.values())
        for statement, (value, lineno) in literals.items():
            if counts[value] != agreed or agreed == 1:
                problems.append(
                    f"{_display(statement.path)}:{lineno}: `{statement.name} = {value!r}` "
                    f"disagrees with the other statements {sorted(values - {value})} "
                    f"[{statement.party}]"
                )
    if problems:
        problems.append(
            f"the extension contract version is split: {', '.join(s.where() for s in literals)}"
        )
        problems.append(
            f"fix: follow {BUMP_PROCEDURE_DOC} (all three literals move together, in one "
            f"change); guard: {THIS_TEST}; policy: {CONTRACT_POLICY_ADR}"
        )
    return problems


# ---------------------------------------------------------------------------
# the guard
# ---------------------------------------------------------------------------


def test_three_contract_version_literals_agree() -> None:
    """G1: SDK, host and harness state one contract version. The guard proper."""
    literals = {statement: read_contract_literal(statement) for statement in CONTRACT_STATEMENTS}
    problems = contract_version_drift(literals)
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize(
    "statement",
    CONTRACT_STATEMENTS,
    ids=[statement.party.split(" ")[0] for statement in CONTRACT_STATEMENTS],
)
def test_each_statement_is_one_unconditional_string_literal(statement: ContractStatement) -> None:
    """Each constant is readable as exactly one module-level string literal.

    A separate pin from the agreement test so a reshaped constant (annotated,
    conditional, derived) fails with its own name rather than as a comparison
    error against a value the guard could not read.
    """
    value, _lineno = read_contract_literal(statement)
    assert value, f"{statement.where()} is an empty string, not a version"


def test_bump_procedure_doc_exists_and_names_this_guard() -> None:
    """The procedure is documentation for this test or it is prose in the wind."""
    doc = REPO_ROOT / BUMP_PROCEDURE_DOC
    assert doc.is_file(), f"{BUMP_PROCEDURE_DOC} is missing"
    text = doc.read_text(encoding="utf-8")
    assert THIS_TEST in text, f"{BUMP_PROCEDURE_DOC} must name the guarding test {THIS_TEST}"
    for statement in CONTRACT_STATEMENTS:
        rel = _display(statement.path)
        assert rel in text, f"{BUMP_PROCEDURE_DOC} must name the literal's file {rel}"
        assert f"`{statement.name}`" in text, (
            f"{BUMP_PROCEDURE_DOC} must name the constant `{statement.name}`"
        )


# ---------------------------------------------------------------------------
# the guard's own negative controls — the comparison must fail on real drift
# ---------------------------------------------------------------------------


def _fabricated(root: Path, versions: Mapping[str, str]) -> tuple[ContractStatement, ...]:
    """Three fabricated statements under ``root`` with the given literal values."""
    statements = []
    for index, (party, version) in enumerate(versions.items()):
        path = root / f"party_{index}.py"
        path.write_text(f'VERSION = "{version}"\n', encoding="utf-8")
        statements.append(
            ContractStatement(
                party=party, path=path, dotted=f"fabricated.party_{index}", name="VERSION"
            )
        )
    return tuple(statements)


def test_guard_passes_when_all_three_move_together(tmp_path: Path) -> None:
    """A coordinated bump is not drift — the guard must not block the procedure."""
    statements = _fabricated(tmp_path, {"sdk": "2.0.0", "host": "2.0.0", "harness": "2.0.0"})
    literals = {statement: read_contract_literal(statement) for statement in statements}
    assert contract_version_drift(literals) == []


@pytest.mark.parametrize(
    ("versions", "odd_party"),
    [
        ({"sdk": "1.1.0", "host": "1.0.0", "harness": "1.0.0"}, "sdk"),
        ({"sdk": "1.0.0", "host": "1.1.0", "harness": "1.0.0"}, "host"),
        ({"sdk": "1.0.0", "host": "1.0.0", "harness": "1.0.1"}, "harness"),
        # Two moved, one left behind: the laggard is the one named.
        ({"sdk": "2.0.0", "host": "1.0.0", "harness": "2.0.0"}, "host"),
        # Nothing agrees: every row is listed.
        ({"sdk": "1.0.1", "host": "1.1.0", "harness": "2.0.0"}, "sdk"),
    ],
    ids=["sdk-bumped", "host-bumped", "harness-patch-bumped", "host-laggard", "three-way-split"],
)
def test_guard_fails_naming_the_odd_statement_out(
    tmp_path: Path, versions: dict[str, str], odd_party: str
) -> None:
    """Deliberately bumping one literal without the others fails, by name.

    This is the acceptance criterion in executable form: the same comparison
    the repository test runs, driven with a drifted input, must report the
    drifted statement (and only it, when the other two agree) and point at the
    bump procedure.
    """
    statements = _fabricated(tmp_path, versions)
    literals = {statement: read_contract_literal(statement) for statement in statements}
    problems = contract_version_drift(literals)
    assert problems, "a one-sided bump was not reported"
    reported = [line for line in problems if line.startswith(str(tmp_path))]
    odd = [line for line in reported if f"[{odd_party}]" in line]
    assert odd, f"the odd statement ({odd_party}) was not named; got:\n" + "\n".join(problems)
    agreeing = sum(1 for v in versions.values() if list(versions.values()).count(v) > 1)
    if agreeing == 2:
        assert len(reported) == 1, "only the odd statement should be reported:\n" + "\n".join(
            problems
        )
    else:
        assert len(reported) == 3
    assert any(BUMP_PROCEDURE_DOC in line for line in problems)
    assert any(THIS_TEST in line for line in problems)


def test_guard_refuses_a_literal_that_is_not_a_version(tmp_path: Path) -> None:
    """A value that is not strict MAJOR.MINOR.PATCH is refused even when all agree."""
    statements = _fabricated(tmp_path, {"sdk": "1.0", "host": "1.0", "harness": "1.0"})
    literals = {statement: read_contract_literal(statement) for statement in statements}
    problems = contract_version_drift(literals)
    assert len([line for line in problems if "MAJOR.MINOR.PATCH" in line]) == 3
    assert not [line for line in problems if "disagrees" in line]


@pytest.mark.parametrize(
    ("source", "complaint"),
    [
        ("", "disappeared"),
        ("VERSION = '1.0.0'\nVERSION = '1.1.0'\n", "bound 2 times"),
        ("if True:\n    VERSION = '1.0.0'\n", "disappeared"),
        ("VERSION = '.'.join(['1', '0', '0'])\n", "string literal"),
        ("VERSION = OTHER\n", "string literal"),
        ("VERSION: str = '1.0.0'\n", ""),  # annotated literal is fine
    ],
    ids=["missing", "rebound", "nested-only", "derived", "alias", "annotated-literal"],
)
def test_reader_refuses_every_shape_it_cannot_trust(
    tmp_path: Path, source: str, complaint: str
) -> None:
    """The reader is the guard's eye: prove it fails closed on each untrusted shape.

    The last case is the control — an annotated literal reads fine, so the
    refusals above are about the shape, not about the reader being unable to
    read anything.
    """
    path = tmp_path / "shape.py"
    path.write_text(source, encoding="utf-8")
    statement = ContractStatement(party="shape", path=path, dotted="shape", name="VERSION")
    if not complaint:
        assert read_contract_literal(statement) == ("1.0.0", 1)
        return
    with pytest.raises(AssertionError, match=complaint):
        read_contract_literal(statement)


def test_reader_refuses_a_missing_file(tmp_path: Path) -> None:
    statement = ContractStatement(
        party="ghost", path=tmp_path / "ghost.py", dotted="ghost", name="VERSION"
    )
    with pytest.raises(AssertionError, match="is missing"):
        read_contract_literal(statement)


# ---------------------------------------------------------------------------
# closing the obvious side doors
# ---------------------------------------------------------------------------


def test_sdk_short_spelling_stays_an_alias_not_a_second_literal() -> None:
    """``CONTRACT_VERSION`` in the SDK must remain ``= EXTENSION_CONTRACT_VERSION``.

    The SDK publishes one value under two spellings on purpose. If the short
    spelling ever becomes its own literal, the SDK can split from itself and
    the three-way comparison above would still pass on the long name alone.
    """
    tree = ast.parse(SDK_ALIAS.read_text(encoding="utf-8"), filename=str(SDK_ALIAS))
    bindings = module_level_assignments(tree, SDK_ALIAS_NAME)
    assert len(bindings) == 1, (
        f"{_display(SDK_ALIAS)}: `{SDK_ALIAS_NAME}` must be bound exactly once as an alias"
    )
    _lineno, value = bindings[0]
    assert isinstance(value, ast.Name) and value.id == SDK_ALIAS_TARGET, (
        f"{_display(SDK_ALIAS)}: `{SDK_ALIAS_NAME}` must be `= {SDK_ALIAS_TARGET}`, not "
        f"{ast.dump(value)[:80]}"
    )


def _literal_contract_version_bindings(root: Path) -> dict[str, list[tuple[int, str, str]]]:
    """Module-level ``*CONTRACT_VERSION* = "<str>"`` under ``root``, by file."""
    found: dict[str, list[tuple[int, str, str]]] = {}
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            targets: list[str] = []
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
                value = node.value
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                targets = [node.target.id]
                value = node.value
            for target in targets:
                if (
                    "CONTRACT_VERSION" in target
                    and isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                ):
                    found.setdefault(_display(path), []).append((node.lineno, target, value.value))
    return found


def test_no_fourth_contract_version_literal_hides_in_the_three_trees() -> None:
    """Every module-level string literal named ``*CONTRACT_VERSION*`` is one of the three.

    A new literal — a copy pasted into a sibling module, a "temporary" pin —
    recreates gap G1 next to the guard that closed it. The three trees hold
    exactly the three statements compared above (the SDK alias is a name
    reference, and the host's ``_CONTRACT_VERSION_RE`` is a compiled regex, so
    neither is a literal binding).
    """
    found: dict[str, list[tuple[int, str, str]]] = {}
    for tree in CONTRACT_TREES:
        for path, bindings in _literal_contract_version_bindings(tree).items():
            found.setdefault(path, []).extend(bindings)
    expected = {_display(statement.path): [statement.name] for statement in CONTRACT_STATEMENTS}
    actual = {path: [name for _line, name, _value in rows] for path, rows in found.items()}
    assert actual == expected, (
        "a contract-version literal exists outside the three guarded statements (or one of "
        f"them moved); found: {found}"
    )


# ---------------------------------------------------------------------------
# runtime cross-check: the scanned file is the file Python executes
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def runtime_literals() -> dict[ContractStatement, str]:
    """Evaluate each scanned module the way Python would and read its constant.

    Prefers the installed module when one is importable — asserting it *is*
    the scanned file — and otherwise executes the scanned file by path under a
    throwaway name, which is how the SDK is reached from this suite (the
    harness suite's environment installs the harness and the product, not the
    SDK). Either way the value compared below came out of the exact bytes the
    static scan read.
    """
    values: dict[ContractStatement, str] = {}
    for statement in CONTRACT_STATEMENTS:
        module = _load(statement)
        value = getattr(module, statement.name)
        assert isinstance(value, str), (
            f"{statement.where()}: runtime value is {type(value).__name__}"
        )
        values[statement] = value
    return values


def _load(statement: ContractStatement) -> ModuleType:
    try:
        spec = importlib.util.find_spec(statement.dotted)
    except ModuleNotFoundError:
        spec = None  # a missing parent package: not importable here, read by path
    if spec is not None and spec.origin:
        module = importlib.import_module(statement.dotted)
        assert module.__file__ is not None, f"{statement.dotted} is importable but has no file"
        assert Path(module.__file__).resolve() == statement.path.resolve(), (
            f"{statement.dotted} resolved to {module.__file__}, not the scanned "
            f"{_display(statement.path)}; the guard would be reading a file nothing executes"
        )
        return module
    by_path = importlib.util.spec_from_file_location(
        f"_contract_drift_guard_{statement.dotted.replace('.', '_')}", statement.path
    )
    assert by_path is not None and by_path.loader is not None
    module = importlib.util.module_from_spec(by_path)
    # Registered for the exec only: a `from __future__ import annotations`
    # dataclass resolves its string annotations through sys.modules at class
    # creation, and the synthetic name must not outlive this load.
    sys.modules[by_path.name] = module
    try:
        by_path.loader.exec_module(module)
    finally:
        sys.modules.pop(by_path.name, None)
    return module


@pytest.mark.parametrize(
    "statement",
    CONTRACT_STATEMENTS,
    ids=[statement.party.split(" ")[0] for statement in CONTRACT_STATEMENTS],
)
def test_scanned_literal_is_what_python_executes(
    runtime_literals: dict[ContractStatement, str], statement: ContractStatement
) -> None:
    """Static and runtime agree per statement, so the scan reads the shipped code."""
    literal, _lineno = read_contract_literal(statement)
    assert runtime_literals[statement] == literal
