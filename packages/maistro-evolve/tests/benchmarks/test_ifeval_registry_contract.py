"""Registry-level dead-end contract for the vendored IFEval families (#2651).

#2628/#2651 AST-flagged ``third_party/ifeval/instructions.py:113-122`` — the
four contract methods raising ``NotImplementedError`` — as a call-it-and-crash
dead end with "zero overrides". Those four lines are the vendored upstream
*abstract base*; every family the registry maps is a concrete override. That
structural fact was previously pinned only indirectly, through the real
adapter's grader tests, which need the optional ``ifeval`` extra and so skip on
a bare install — exactly the environment where a dead end would slip back in
unnoticed.

These tests pin it twice:

* **Statically, stdlib-only, always run.** The vendored source is parsed with
  ``ast``: only ``Instruction`` may carry raise-only contract stubs, and every
  class registered in ``INSTRUCTION_DICT`` must override the full four-method
  contract with real bodies. The registry is likewise read from source (its
  keys are ``_KEYWORD + "existence"``-style expressions over module constants,
  evaluated here), so the check never imports the vendored modules and cannot
  be defeated by an import error on a bare install.
* **At runtime, gated on the same probe the real harness uses.** Each
  registered family is instantiated, built with its official corpus kwargs
  (the exact kwargs the official grader feeds it), and all four contract
  methods are called — so a dead end, a bad override, or a contract-shape
  regression crashes here, per family.

The vendored files are byte-pinned (``scripts/vendor_ifeval.py --check``), so
they cannot drift silently; what CAN drift is the registration and the
override shape around them. That is what these tests hold.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from maistro_evolve.benchmarks import ifeval_real

_THIRD_PARTY = Path(ifeval_real.__file__).parent / "third_party" / "ifeval"
_INSTRUCTIONS = _THIRD_PARTY / "instructions.py"
_REGISTRY = _THIRD_PARTY / "instructions_registry.py"
_CORPUS = _THIRD_PARTY / "data" / "input_data.jsonl"

CONTRACT_METHODS = (
    "build_description",
    "get_instruction_args",
    "get_instruction_args_keys",
    "check_following",
)

# Same gate as the real adapter: grader deps + corpus + both punkt resources.
# Without it the static tests still run; only the runtime exercise skips.
_ifeval_ok, _ifeval_reason = ifeval_real.available()
needs_grader = pytest.mark.skipif(not _ifeval_ok, reason=_ifeval_reason or "grader unavailable")


def _raise_only(fn: ast.FunctionDef) -> bool:
    """True if the function's body is just ``raise ...`` (docstring allowed)."""
    body = [
        s for s in fn.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))
    ]
    return len(body) == 1 and isinstance(body[0], ast.Raise)


def _classes_with_contract_methods(tree: ast.Module) -> dict[str, dict[str, ast.FunctionDef]]:
    return {
        node.name: {
            fn.name: fn
            for fn in node.body
            if isinstance(fn, ast.FunctionDef) and fn.name in CONTRACT_METHODS
        }
        for node in tree.body
        if isinstance(node, ast.ClassDef)
    }


def _registered_class_names() -> set[str]:
    """Class names referenced by ``INSTRUCTION_DICT``, read from source only."""
    tree = ast.parse(_REGISTRY.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for value in node.values:
                for sub in ast.walk(value):
                    if (
                        isinstance(sub, ast.Attribute)
                        and isinstance(sub.value, ast.Name)
                        and sub.value.id == "instructions"
                    ):
                        names.add(sub.attr)
    return names


def _registered_instruction_ids() -> set[str]:
    """``INSTRUCTION_DICT`` keys, read from source only.

    Upstream writes keys as ``_KEYWORD + "existence"`` over module-level string
    constants, so a plain Constant walk is not enough; evaluate the two-term
    additions over the constants defined above the dict.
    """
    tree = ast.parse(_REGISTRY.read_text(encoding="utf-8"))
    constants: dict[str, str] = {}
    dict_keys: list[ast.expr] = []
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "INSTRUCTION_DICT" for t in node.targets
        ):
            dict_keys = list(node.value.keys)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id.isupper()
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                ):
                    constants[target.id] = str(node.value.value)

    resolved: set[str] = set()
    for key in dict_keys:
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            resolved.add(str(key.value))
        elif (
            isinstance(key, ast.BinOp)
            and isinstance(key.op, ast.Add)
            and isinstance(key.left, ast.Name)
            and isinstance(key.right, ast.Constant)
            and isinstance(key.right.value, str)
        ):
            resolved.add(constants[key.left.id] + str(key.right.value))
        else:  # pragma: no cover - upstream never writes another key shape
            raise AssertionError(f"unrecognized INSTRUCTION_DICT key shape: {ast.dump(key)}")
    return resolved


def _corpus_kwargs() -> dict[str, dict[str, object]]:
    """Each family's ``build_description`` kwargs, taken from the official corpus.

    The corpus is the exam: these are the exact kwargs the official grader
    passes to ``build_description`` for real prompts, so exercising the
    families with them is the reachable production behavior, not a synthetic
    call the vendored code never sees.
    """
    kwargs_by_iid: dict[str, dict[str, object]] = {}
    for line in _CORPUS.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        for iid, kwargs in zip(record["instruction_id_list"], record["kwargs"], strict=True):
            kwargs_by_iid.setdefault(iid, kwargs)
    return kwargs_by_iid


class TestOnlyTheAbstractBaseMayRaise:
    """The #2628 claim, pinned at the source level, on every install."""

    def test_abstract_base_carries_all_four_upstream_stubs(self) -> None:
        tree = ast.parse(_INSTRUCTIONS.read_text(encoding="utf-8"))
        base = _classes_with_contract_methods(tree)["Instruction"]
        assert set(base) == set(CONTRACT_METHODS)
        for name, fn in base.items():
            assert _raise_only(fn), f"Instruction.{name} is no longer the upstream stub"

    def test_no_concrete_class_has_a_raise_only_contract_method(self) -> None:
        tree = ast.parse(_INSTRUCTIONS.read_text(encoding="utf-8"))
        offenders: list[str] = []
        for name, methods in _classes_with_contract_methods(tree).items():
            if name == "Instruction":
                continue
            for meth_name, fn in methods.items():
                if _raise_only(fn):
                    offenders.append(f"{name}.{meth_name}")
        assert offenders == [], f"raise-only contract methods crept back in: {offenders}"


class TestRegisteredFamiliesAreImplemented:
    def test_every_registered_family_overrides_the_full_contract(self) -> None:
        tree = ast.parse(_INSTRUCTIONS.read_text(encoding="utf-8"))
        classes = _classes_with_contract_methods(tree)
        missing: list[str] = []
        for name in sorted(_registered_class_names()):
            defined = classes.get(name, {})
            for meth in CONTRACT_METHODS:
                fn = defined.get(meth)
                if fn is None or _raise_only(fn):
                    missing.append(f"{name}.{meth}")
        assert missing == [], f"registered families with dead contract methods: {missing}"


class TestRuntimeExercise:
    """Call the contract for real, with the kwargs the official grader uses.

    Skips where the real adapter itself is unavailable — the static tests
    above already covered the shape on those installs.
    """

    @needs_grader
    def test_ast_derived_registry_matches_the_real_one(self) -> None:
        from maistro_evolve.benchmarks.third_party.ifeval import instructions_registry

        real = {cls.__name__ for cls in instructions_registry.INSTRUCTION_DICT.values()}
        assert _registered_class_names() == real

    @needs_grader
    def test_every_family_builds_args_and_judges(self) -> None:
        from maistro_evolve.benchmarks.third_party.ifeval import instructions_registry

        kwargs_by_iid = _corpus_kwargs()
        problems: list[str] = []
        for iid, cls in sorted(instructions_registry.INSTRUCTION_DICT.items()):
            inst = cls(iid)
            description = inst.build_description(**kwargs_by_iid[iid])
            if not (isinstance(description, str) and description):
                problems.append(f"{iid}: empty/non-str build_description")
            # Upstream's own contract: None when the family takes no args.
            args = inst.get_instruction_args()
            if not (args is None or isinstance(args, dict)):
                problems.append(f"{iid}: get_instruction_args -> {type(args).__name__}")
            keys = inst.get_instruction_args_keys()
            if not (isinstance(keys, list) and all(isinstance(k, str) for k in keys)):
                problems.append(f"{iid}: get_instruction_args_keys -> {keys!r}")
            verdict = inst.check_following("Hello world. This is a plain response.")
            if not isinstance(verdict, bool):
                problems.append(f"{iid}: check_following -> {type(verdict).__name__}")
        assert problems == [], f"families violating the upstream contract: {problems}"

    def test_official_corpus_covers_every_registered_family(self) -> None:
        """Stdlib-only: corpus ids vs source-derived registry ids.

        A family registered but never exercised by the official corpus is a
        gap in the runtime pin above AND a family whose official kwargs this
        repo never observes — flag it rather than silently skipping it.
        """
        kwargs_by_iid = _corpus_kwargs()
        uncovered = sorted(_registered_instruction_ids() - set(kwargs_by_iid))
        assert uncovered == [], f"families the official corpus never exercises: {uncovered}"
